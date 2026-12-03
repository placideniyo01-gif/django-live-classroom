import json
from channels.generic.websocket import AsyncWebsocketConsumer

ROOMS_DATA = {}


def get_room(room_name):
    if room_name not in ROOMS_DATA:
        ROOMS_DATA[room_name] = {
            'banned_ips': set(),
            'participants': {},  # channel_name -> {'name': ..., 'role': ..., 'muted': False, 'can_screen': False}
            'waiting': {},       # channel_name -> {'name': ..., 'ip': ...}
        }
    return ROOMS_DATA[room_name]


class ClassroomConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.room_name = self.scope['url_route']['kwargs']['room_name']
        self.room_group_name = f'class_{self.room_name}'
        self.user_id = self.channel_name

        get_room(self.room_name)

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        room = ROOMS_DATA.get(self.room_name)
        if room:
            room['participants'].pop(self.user_id, None)
            room['waiting'].pop(self.user_id, None)
            await self.broadcast_room_state(room)

        await self.channel_layer.group_send(
            self.room_group_name,
            {'type': 'user_left', 'user_id': self.user_id}
        )
        await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def broadcast_room_state(self, room):
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'room_state_sync',
                'participants': room['participants'],
                'waiting': {
                    uid: {'name': info['name']}
                    for uid, info in room['waiting'].items()
                },
            }
        )

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
        except Exception:
            return

        action = data.get('action')
        room = get_room(self.room_name)
        client_tuple = self.scope.get('client')
        client_ip = client_tuple[0] if client_tuple else '127.0.0.1'

        if action == 'join_request':
            username = (data.get('username') or 'Umunyeshuri').strip()
            role = 'lecturer' if data.get('role') == 'lecturer' else 'student'

            if client_ip in room['banned_ips'] and role != 'lecturer':
                await self.send(text_data=json.dumps({'type': 'banned'}))
                await self.close()
                return

            if role == 'lecturer':
                room['waiting'].pop(self.user_id, None)
                room['participants'][self.user_id] = {
                    'name': username,
                    'role': 'lecturer',
                    'muted': False,
                    'can_screen': True,
                }
                await self.send(text_data=json.dumps({
                    'type': 'admitted',
                    'user_id': self.user_id,
                    'participants': room['participants'],
                    'waiting': {
                        uid: {'name': info['name']}
                        for uid, info in room['waiting'].items()
                    },
                }))
                await self.broadcast_room_state(room)
            else:
                room['waiting'][self.user_id] = {'name': username, 'ip': client_ip}
                await self.send(text_data=json.dumps({'type': 'waiting_room'}))
                await self.broadcast_room_state(room)

        elif action == 'admit_user':
            target_id = data.get('target_id')
            if target_id in room['waiting']:
                user_info = room['waiting'].pop(target_id)
                room['participants'][target_id] = {
                    'name': user_info['name'],
                    'role': 'student',
                    'muted': False,
                    'can_screen': False,
                }
                await self.channel_layer.send(target_id, {
                    'type': 'admit_notification',
                    'user_id': target_id,
                    'participants': room['participants'],
                })
                await self.broadcast_room_state(room)

        elif action == 'reject_user':
            target_id = data.get('target_id')
            room['waiting'].pop(target_id, None)
            await self.channel_layer.send(target_id, {'type': 'reject_notification'})
            await self.broadcast_room_state(room)

        elif action in ['kick_user', 'ban_user']:
            target_id = data.get('target_id')
            is_ban = (action == 'ban_user')
            if is_ban:
                p_info = room['participants'].get(target_id)
                w_info = room['waiting'].get(target_id)
                if w_info and w_info.get('ip'):
                    room['banned_ips'].add(w_info['ip'])
                elif p_info and p_info.get('ip'):
                    room['banned_ips'].add(p_info['ip'])

            room['participants'].pop(target_id, None)
            room['waiting'].pop(target_id, None)
            await self.channel_layer.send(target_id, {
                'type': 'kicked_notification',
                'banned': is_ban,
            })
            await self.broadcast_room_state(room)

        elif action in ['force_mute', 'allow_unmute', 'allow_screen', 'end_class']:
            target_id = data.get('target_id')
            if action == 'force_mute':
                if target_id == 'all':
                    for uid, p in room['participants'].items():
                        if p.get('role') != 'lecturer':
                            p['muted'] = True
                elif target_id in room['participants']:
                    room['participants'][target_id]['muted'] = True
            elif action == 'allow_unmute' and target_id in room['participants']:
                room['participants'][target_id]['muted'] = False
            elif action == 'allow_screen' and target_id in room['participants']:
                room['participants'][target_id]['can_screen'] = True

            if target_id == 'all':
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {'type': 'admin_command', 'command': action}
                )
            else:
                await self.channel_layer.send(target_id, {
                    'type': 'admin_command', 'command': action
                })
            await self.broadcast_room_state(room)

        elif action in ['chat', 'raise_hand']:
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'broadcast_event',
                    'payload': data,
                    'sender_id': self.user_id,
                }
            )

        elif action == 'webrtc_signal':
            target_id = data.get('target_id')
            if target_id:
                await self.channel_layer.send(target_id, {
                    'type': 'webrtc_relay',
                    'sender_id': self.user_id,
                    'signal': data.get('signal'),
                })

    async def room_state_sync(self, event):
        await self.send(text_data=json.dumps({
            'type': 'room_state_sync',
            'participants': event['participants'],
            'waiting': event['waiting'],
        }))

    async def admit_notification(self, event):
        await self.send(text_data=json.dumps({
            'type': 'admitted',
            'user_id': event['user_id'],
            'participants': event['participants'],
        }))

    async def reject_notification(self, event):
        await self.send(text_data=json.dumps({'type': 'rejected'}))

    async def kicked_notification(self, event):
        await self.send(text_data=json.dumps({
            'type': 'kicked',
            'banned': event['banned'],
        }))

    async def user_left(self, event):
        await self.send(text_data=json.dumps(event))

    async def admin_command(self, event):
        await self.send(text_data=json.dumps(event))

    async def broadcast_event(self, event):
        await self.send(text_data=json.dumps({
            'type': 'event',
            'sender_id': event['sender_id'],
            'payload': event['payload'],
        }))

    async def webrtc_relay(self, event):
        await self.send(text_data=json.dumps({
            'type': 'webrtc_signal',
            'sender_id': event['sender_id'],
            'signal': event['signal'],
        }))
