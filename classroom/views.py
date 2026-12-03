import json
import time
import uuid
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

ROOMS = {}
STALE_SECONDS = 45


def favicon(request):
    return HttpResponse(status=204)


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or '127.0.0.1'


def _get_room(room_name):
    if room_name not in ROOMS:
        ROOMS[room_name] = {
            'ended': False,
            'banned_ips': set(),
            'waiting': {},
            'participants': {},
            'messages': [],
            'screen_owner': None,
            'screen_owner_name': '',
            'screen_active': False,
            'shared_frame': '',
            'audio_seq': 0,
            'audio_owner': None,
            'audio_owner_name': '',
            'audio_chunk': '',
            'audio_mime': 'audio/webm',
            'voice_seq': 0,
            'voice_owner': None,
            'voice_owner_name': '',
            'voice_pcm': '',
            'voice_rate': 16000,
        }
    return ROOMS[room_name]


def _clear_screen(room):
    room['screen_active'] = False
    room['screen_owner'] = None
    room['screen_owner_name'] = ''
    room['shared_frame'] = ''


def _clear_audio(room):
    room['audio_owner'] = None
    room['audio_owner_name'] = ''
    room['audio_chunk'] = ''
    room['voice_owner'] = None
    room['voice_owner_name'] = ''
    room['voice_pcm'] = ''


def _cleanup(room):
    now = time.time()
    for cid in [k for k, v in room['waiting'].items() if now - v.get('seen', now) > STALE_SECONDS]:
        room['waiting'].pop(cid, None)
    for cid in [k for k, v in room['participants'].items() if now - v.get('seen', now) > STALE_SECONDS]:
        room['participants'].pop(cid, None)
        if room.get('screen_owner') == cid:
            _clear_screen(room)
        if room.get('audio_owner') == cid or room.get('voice_owner') == cid:
            _clear_audio(room)


def index(request):
    return render(request, 'classroom/index.html')


def room(request, room_name):
    role = request.GET.get('role', 'student')
    if role not in ('lecturer', 'student'):
        role = 'student'
    username = request.GET.get('name', '')
    return render(request, 'classroom/room.html', {
        'room_name': room_name,
        'role': role,
        'username': username,
    })


@csrf_exempt
def api_join(request, room_name):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    data = json.loads(request.body.decode('utf-8') or '{}')
    username = (data.get('name') or '').strip()
    role = 'lecturer' if data.get('role') == 'lecturer' else 'student'
    ip = _client_ip(request)

    room = _get_room(room_name)
    _cleanup(room)

    if ip in room['banned_ips'] and role != 'lecturer':
        return JsonResponse({'status': 'banned', 'message': 'Wahagaritswe burundu (Banned) muri iri shuri.'})

    if room['ended'] and role != 'lecturer':
        return JsonResponse({'status': 'ended', 'message': 'Ishuri ryarangiye.'})

    cid = (data.get('client_id') or '').strip() or str(uuid.uuid4())
    now = time.time()

    if role == 'lecturer':
        room['ended'] = False
        room['waiting'].pop(cid, None)
        room['participants'][cid] = {
            'id': cid,
            'name': username or 'Lecturer',
            'role': 'lecturer',
            'muted': False,
            'can_screen': True,
            'hand': False,
            'seen': now,
        }
        return JsonResponse({'status': 'admitted', 'client_id': cid})

    if cid in room['participants']:
        room['participants'][cid]['seen'] = now
        return JsonResponse({'status': 'admitted', 'client_id': cid})

    room['waiting'][cid] = {
        'id': cid,
        'name': username or 'Umunyeshuri',
        'ip': ip,
        'seen': now,
    }
    return JsonResponse({'status': 'waiting', 'client_id': cid})


def api_state(request, room_name):
    cid = (request.GET.get('client_id') or '').strip()
    role = request.GET.get('role', 'student')
    last_audio_seq = int(request.GET.get('audio_seq') or '0')
    last_voice_seq = int(request.GET.get('voice_seq') or '0')
    room = _get_room(room_name)
    _cleanup(room)

    now = time.time()
    if cid in room['waiting']:
        room['waiting'][cid]['seen'] = now
        status = 'waiting'
    elif cid in room['participants']:
        room['participants'][cid]['seen'] = now
        status = 'admitted'
    elif room['ended'] and role != 'lecturer':
        status = 'ended'
    elif cid:
        status = 'removed'
    else:
        status = 'unknown'

    me = dict(room['participants'].get(cid, {}))
    if role == 'lecturer' or me.get('role') == 'lecturer':
        me['muted'] = False

    waiting_public = [{'id': v['id'], 'name': v['name']} for v in room['waiting'].values()]
    participants_public = [
        {
            'id': v['id'],
            'name': v['name'],
            'role': v['role'],
            'muted': False if v.get('role') == 'lecturer' else v.get('muted', False),
            'can_screen': v.get('can_screen', False),
            'hand': v.get('hand', False),
        }
        for v in room['participants'].values()
    ]

    has_new_audio = (
        room['audio_seq'] > last_audio_seq
        and bool(room['audio_chunk'])
        and room['audio_owner'] != cid
        and not me.get('muted', False)
    )

    v_seq = room.get('voice_seq', 0)
    v_owner = room.get('voice_owner')
    v_pcm = room.get('voice_pcm', '')
    v_rate = room.get('voice_rate', 16000)
    has_new_voice = (
        v_seq > last_voice_seq
        and bool(v_pcm)
        and v_owner != cid
        and not me.get('muted', False)
    )

    return JsonResponse({
        'status': status,
        'ended': room['ended'],
        'me': me,
        'waiting': waiting_public,
        'participants': participants_public,
        'messages': room['messages'][-100:],
        'screen_active': room['screen_active'],
        'screen_owner': room['screen_owner'],
        'screen_owner_name': room['screen_owner_name'],
        'shared_frame': room['shared_frame'],
        'audio_seq': room['audio_seq'],
        'audio_owner': room['audio_owner'] if has_new_audio else None,
        'audio_owner_name': room['audio_owner_name'] if has_new_audio else '',
        'audio_chunk': room['audio_chunk'] if has_new_audio else '',
        'audio_mime': room['audio_mime'],
        'voice_seq': v_seq,
        'voice_owner': v_owner if has_new_voice else None,
        'voice_owner_name': room.get('voice_owner_name', '') if has_new_voice else '',
        'voice_pcm': v_pcm if has_new_voice else '',
        'voice_rate': v_rate,
    })


@csrf_exempt
def api_screen_frame(request, room_name):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    data = json.loads(request.body.decode('utf-8') or '{}')
    actor_id = (data.get('client_id') or '').strip()
    frame = data.get('frame') or ''
    owner_name = (data.get('username') or '').strip()

    room = _get_room(room_name)
    if actor_id in room['participants']:
        room['participants'][actor_id]['seen'] = time.time()
        if not owner_name:
            owner_name = room['participants'][actor_id].get('name', 'User')

    if frame and frame.startswith('data:image/'):
        room['screen_active'] = True
        room['screen_owner'] = actor_id
        room['screen_owner_name'] = owner_name or 'Umuntu mu ishuri'
        room['shared_frame'] = frame

    return JsonResponse({'ok': True})


@csrf_exempt
def api_audio_chunk(request, room_name):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    data = json.loads(request.body.decode('utf-8') or '{}')
    actor_id = (data.get('client_id') or '').strip()
    chunk = data.get('chunk') or ''
    mime = (data.get('mime') or 'audio/webm').strip()
    speaker_name = (data.get('username') or '').strip()

    room = _get_room(room_name)
    if actor_id not in room['participants']:
        return JsonResponse({'ok': False})

    p = room['participants'][actor_id]
    p['seen'] = time.time()

    if p.get('muted', False) and p.get('role') != 'lecturer':
        return JsonResponse({'ok': False, 'muted': True})

    if chunk and len(chunk) < 800000:
        room['audio_seq'] += 1
        room['audio_owner'] = actor_id
        room['audio_owner_name'] = speaker_name or p.get('name', 'User')
        room['audio_chunk'] = chunk
        room['audio_mime'] = mime

    return JsonResponse({'ok': True, 'audio_seq': room['audio_seq']})


@csrf_exempt
def api_voice_frame(request, room_name):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    data = json.loads(request.body.decode('utf-8') or '{}')
    actor_id = (data.get('client_id') or '').strip()
    pcm_b64 = data.get('pcm') or ''
    sample_rate = int(data.get('sample_rate') or 16000)
    speaker_name = (data.get('username') or '').strip()

    room = _get_room(room_name)
    if actor_id not in room['participants']:
        return JsonResponse({'ok': False})

    p = room['participants'][actor_id]
    p['seen'] = time.time()

    if p.get('role') == 'lecturer':
        p['muted'] = False
    elif p.get('muted', False):
        return JsonResponse({'ok': False, 'muted': True})

    if pcm_b64 and len(pcm_b64) < 350000:
        room['voice_seq'] += 1
        room['voice_owner'] = actor_id
        room['voice_owner_name'] = speaker_name or p.get('name', 'User')
        room['voice_pcm'] = pcm_b64
        room['voice_rate'] = sample_rate

    return JsonResponse({'ok': True, 'voice_seq': room['voice_seq']})


@csrf_exempt
def api_action(request, room_name):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    data = json.loads(request.body.decode('utf-8') or '{}')
    action = data.get('action')
    actor_id = (data.get('client_id') or '').strip()
    target_id = (data.get('target_id') or '').strip()

    room = _get_room(room_name)
    _cleanup(room)
    now = time.time()

    if actor_id in room['participants']:
        room['participants'][actor_id]['seen'] = now

    actor = room['participants'].get(actor_id, {})
    actor_name = (data.get('username') or actor.get('name') or 'User').strip()
    is_lecturer = (actor.get('role') == 'lecturer') or (data.get('role') == 'lecturer')

    if action == 'admit' and is_lecturer:
        w = room['waiting'].pop(target_id, None)
        if w:
            room['participants'][target_id] = {
                'id': target_id,
                'name': w['name'],
                'role': 'student',
                'muted': False,
                'can_screen': False,
                'hand': False,
                'seen': now,
            }

    elif action == 'reject' and is_lecturer:
        room['waiting'].pop(target_id, None)

    elif action == 'kick' and is_lecturer:
        room['participants'].pop(target_id, None)
        room['waiting'].pop(target_id, None)
        if room.get('screen_owner') == target_id:
            _clear_screen(room)
        if room.get('audio_owner') == target_id or room.get('voice_owner') == target_id:
            _clear_audio(room)

    elif action == 'ban' and is_lecturer:
        w = room['waiting'].pop(target_id, None)
        p = room['participants'].pop(target_id, None)
        ban_ip = (w or {}).get('ip') or (p or {}).get('ip')
        if ban_ip:
            room['banned_ips'].add(ban_ip)
        if room.get('screen_owner') == target_id:
            _clear_screen(room)
        if room.get('audio_owner') == target_id or room.get('voice_owner') == target_id:
            _clear_audio(room)

    elif action == 'mute_user' and is_lecturer:
        if target_id in room['participants'] and room['participants'][target_id]['role'] != 'lecturer':
            room['participants'][target_id]['muted'] = True
            if room.get('audio_owner') == target_id or room.get('voice_owner') == target_id:
                _clear_audio(room)

    elif action == 'unmute_user' and is_lecturer:
        if target_id in room['participants']:
            room['participants'][target_id]['muted'] = False

    elif action == 'mute_all' and is_lecturer:
        for uid, p in room['participants'].items():
            if p.get('role') == 'lecturer':
                p['muted'] = False
            else:
                p['muted'] = True
        if room.get('audio_owner') and room['participants'].get(room['audio_owner'], {}).get('role') != 'lecturer':
            room['audio_owner'] = None
            room['audio_chunk'] = ''
        if room.get('voice_owner') and room['participants'].get(room['voice_owner'], {}).get('role') != 'lecturer':
            room['voice_owner'] = None
            room['voice_pcm'] = ''

    elif action == 'allow_screen' and is_lecturer:
        if target_id in room['participants']:
            room['participants'][target_id]['can_screen'] = True

    elif action == 'screen_state':
        active = bool(data.get('active'))
        frame = data.get('frame') or ''
        if active:
            room['screen_active'] = True
            room['screen_owner'] = actor_id
            room['screen_owner_name'] = actor_name
            if frame:
                room['shared_frame'] = frame
        else:
            if room.get('screen_owner') == actor_id or is_lecturer:
                _clear_screen(room)

    elif action == 'raise_hand':
        if actor_id in room['participants']:
            room['participants'][actor_id]['hand'] = not bool(room['participants'][actor_id].get('hand'))

    elif action == 'chat':
        text = (data.get('message') or '').strip()
        if text:
            room['messages'].append({
                'id': str(uuid.uuid4())[:8],
                'sender': actor_name,
                'text': text,
            })

    elif action == 'end_class' and is_lecturer:
        room['ended'] = True
        room['waiting'].clear()
        room['participants'].clear()
        _clear_screen(room)
        _clear_audio(room)

    elif action == 'leave':
        room['participants'].pop(actor_id, None)
        room['waiting'].pop(actor_id, None)
        if room.get('screen_owner') == actor_id:
            _clear_screen(room)
        if room.get('audio_owner') == actor_id or room.get('voice_owner') == actor_id:
            _clear_audio(room)

    return JsonResponse({'ok': True})
