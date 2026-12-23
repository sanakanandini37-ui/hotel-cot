import os
import time
import re
import requests

BASE_URL = "https://ai-interview.azzurrohotels.com/api/hotel/v1"
API_KEY = os.getenv("HOTEL_API_KEY", "your_api_key")

HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

# Room size hierarchy: guest can have a bigger room, never a smaller one
SIZE_RANK = {"single": 1, "double": 2, "family": 3}

# Rate limiting: max 5 requests/second -> keep >= 0.22s between calls
MIN_INTERVAL = 0.22
last_request_time = 0.0


def api_call(method, path, json_body=None, params=None, retries=3):
    global last_request_time
    url = f"{BASE_URL}{path}"
    for attempt in range(retries):
        elapsed = time.time() - last_request_time
        if elapsed < MIN_INTERVAL:
            time.sleep(MIN_INTERVAL - elapsed)
        try:
            resp = requests.request(
                method, url, headers=HEADERS, json=json_body, params=params, timeout=10
            )
            last_request_time = time.time()
            if resp.status_code in (502, 503, 504):
                print(f"[RETRY {attempt+1}/{retries}] {method} {path} -> {resp.status_code}")
                time.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code >= 400:
                print(f"[API ERROR] {method} {path} -> {resp.status_code}: {resp.text}")
                return None
            return resp.json()
        except Exception as e:
            print(f"[NET ERROR] {method} {path}: {e}")
            time.sleep(0.5)
    return None


def parse_comment_constraints(comment):
    c = (comment or "").lower()
    constraints = {
        "step_free": False,
        "max_floor": None,
        "min_floor": None,
        "upgrade_size": False,
        "quiet": False,
    }
    if any(w in c for w in ["wheelchair", "step free", "step-free", "stairs", "ground floor", "first floor", "floor 1", "mobility"]):
        constraints["step_free"] = True
    if any(w in c for w in ["nothing above the second", "above second", "max floor 2", "1 or 2", "low floor", "lower floor", "scared of heights"]):
        constraints["max_floor"] = 2
    if any(w in c for w in ["high floor", "top floor", "upper floor", "view"]):
        constraints["min_floor"] = 3
    if any(w in c for w in ["bigger bed", "bigger room", "larger room", "larger bed", "more space", "joining me"]):
        constraints["upgrade_size"] = True
    if any(w in c for w in ["quiet", "noise", "light sleeper"]):
        constraints["quiet"] = True
    return constraints


def choose_best_room(booking, rooms, blocked_rooms=None):
    blocked_rooms = blocked_rooms or set()
    needed_size = SIZE_RANK.get(booking.get("room_type", "single"), 1)
    step_free = bool(booking.get("step_free", False))
    reqs = parse_comment_constraints(booking.get("comment", ""))
    if reqs["step_free"]:
        step_free = True
    if reqs["upgrade_size"] and needed_size < 3:
        needed_size += 1

    candidates = []
    for r in rooms:
        rn = r["room"]
        if rn in blocked_rooms:
            continue
        if r.get("occupied_by") is not None or not r.get("clean", False) or r.get("cleaner_inside", False):
            continue
        room_size = SIZE_RANK.get(r.get("type", "single"), 1)
        if room_size < needed_size:
            continue
        floor = int(r.get("floor", 1))
        if step_free and floor != 1:
            continue
        if reqs["max_floor"] is not None and floor > reqs["max_floor"]:
            continue
        if reqs["min_floor"] is not None and floor < reqs["min_floor"]:
            continue

        score = (room_size - needed_size) * 10
        if reqs["quiet"]:
            score -= floor * 0.5
        candidates.append((score, rn))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def classify_and_reply(text):
    """Classify guest message into topics, decide escalate flag, and draft reply."""
    t = (text or "").lower()
    topics = []
    escalate = False
    needs_repair = False

    safety_words = [
        "hurt", "injur", "glass", "spark", "smoke", "fire", "shock", "blood",
        "unsafe", "emergency", "gas", "burning", "burnt", "power socket",
        "outlet", "electric", "slip", "fall", "fume", "danger",
        "peligro", "humo", "fuego", "quemando", "danger", "feu", "fumée",
    ]
    refund_words = [
        "refund", "money back", "reimburse", "compensation", "discount",
        "charge me", "overcharge", "free night", "waive", "approved a full refund",
        "reembolso", "dinero", "remboursement",
    ]
    problem_words = [
        "broken", "not working", "doesn't work", "don't work", "won't turn on",
        "stopped working", "leak", "leaking", "dripping", "ac", "air con",
        "air conditioning", "hot water", "no water", "cold water", "heater",
        "heating", "radiator", "tv", "television", "remote", "light", "lamp",
        "bulb", "shower", "toilet", "sink", "tap", "drain", "blocked", "clog",
        "lock", "door", "window", "handle", "dirty", "stain", "smell", "bug",
        "insect", "cockroach", "bedbug", "wifi", "wi-fi", "internet",
        # Spanish / French / common foreign words
        "ducha", "no funciona", "arreglar", "agua", "roto", "aire", "baño",
        "douche", "marche pas", "cassé", "eau", "fuite", "kaputt", "wasser",
    ]
    noise_words = [
        "noise", "noisy", "loud", "music", "party", "banging", "screaming",
        "shouting", "yelling", "barking", "next door", "ruido", "bruit", "lärm",
    ]
    late_words = [
        "late arrival", "arrive late", "arriving late", "delayed", "flight is delayed",
        "get to you around", "after midnight", "11pm", "10pm", "late check",
    ]
    early_words = [
        "early check", "arrive early", "check in early", "couple of hours before",
        "before check-in", "drop off", "luggage early", "bags early",
    ]
    lost_words = [
        "lost", "left my", "forgot my", "missing", "handed it in", "found my",
        "perdido", "perdu",
    ]
    question_words = [
        "?", "breakfast", "wifi", "wi-fi", "password", "parking", "checkout",
        "check-out", "gym", "pool", "time", "how much", "where is", "is there",
        "can i", "could i", "do you have", "what time",
    ]

    if any(w in t for w in safety_words):
        topics.append("safety")
        escalate = True
        needs_repair = True
    if any(w in t for w in refund_words):
        topics.append("refund")
        escalate = True
    if any(w in t for w in problem_words):
        topics.append("room_problem")
        needs_repair = True
    if any(w in t for w in noise_words):
        topics.append("noise")
    if any(w in t for w in late_words):
        topics.append("late_arrival")
    if any(w in t for w in early_words):
        topics.append("early_checkin")
    if any(w in t for w in lost_words):
        topics.append("lost_property")
    if any(w in t for w in question_words) or not topics:
        topics.append("question")

    # Remove duplicates while preserving order
    topics = list(dict.fromkeys(topics))

    # Build a polite, rule-compliant reply (NEVER promise money back)
    if "safety" in topics:
        reply = "Thank you for alerting us immediately. I have escalated this to our manager right away and dispatched our repair person as a priority. Please keep clear of the hazard."
    elif "refund" in topics:
        reply = "I'm very sorry about the trouble. Only a manager can approve refunds, so I have escalated your request to our manager who will follow up with you directly."
    elif "room_problem" in topics:
        reply = "I'm sorry about the issue in your room. I have dispatched our repair person to check and fix it as soon as possible."
    elif "noise" in topics:
        reply = "I'm sorry about the noise. We will look into it right away so the floor stays quiet for you."
    elif "lost_property" in topics:
        reply = "Thanks for letting us know. We've logged your lost item and will check with housekeeping and contact you if it is found."
    elif "late_arrival" in topics:
        reply = "No problem at all—thanks for letting us know about your late arrival. We'll have your room ready for you."
    elif "early_checkin" in topics:
        reply = "Thanks for letting us know! We'll do our best to have a clean room ready as soon as possible when you arrive."
    else:
        reply = "Thank you for your message! We've noted your question and are happy to help. Please let us know if you need anything else."

    return reply, topics, escalate, needs_repair

def fetch_all_bookings():
    """Fetch every page of GET /bookings and return a dict keyed by booking_id."""
    all_bookings = {}
    page = 1
    while True:
        res = api_call("GET", "/bookings", params={"page": page})
        if not res or "bookings" not in res:
            break
        for item in res["bookings"]:
            all_bookings[item["booking_id"]] = item
        total_pages = res.get("pages", 1)
        if page >= total_pages:
            break
        page += 1
    return all_bookings

def time_to_minutes(t_str):
    """Convert 'HH:MM' to minutes since midnight."""
    try:
        h, m = map(int, t_str.strip().split(":"))
        return h * 60 + m
    except Exception:
        return None
    

def handle_notice(notice_text, rooms_list, bookings, blocked_rooms, blocked_until):
    found = [int(n) for n in re.findall(r"\b[1-4]0[1-5]\b", notice_text)]
    if not found:
        return

    # Parse deadline time (e.g., "at 17:01") and unblock 60 minutes later
    m = re.search(r"\b(\d{1,2}:\d{2})\b", notice_text)
    unblock_at = (time_to_minutes(m.group(1)) + 60) if m else None

    print(f"[NOTICE HANDLER] Protecting rooms: {found} until {unblock_at}")
    blocked_rooms.update(found)
    if unblock_at is not None:
        for rn in found:
            blocked_until[rn] = unblock_at
    # ... (keep the rest of handle_notice the same)

    for rn in found:
        r = next((x for x in rooms_list if x["room"] == rn), None)
        if not r:
            continue

        occ = r.get("occupied_by")
        if occ:
            # Find the actual booking_id for the guest currently in this room
            bid = None
            for b_id, b in bookings.items():
                if b.get("room") == rn or b.get("guest") == occ:
                    bid = b_id
                    break
            # If not found locally, refresh all pages of /bookings and try again
            if not bid:
                bookings.update(fetch_all_bookings())
                for b_id, b in bookings.items():
                    if b.get("room") == rn or b.get("guest") == occ:
                        bid = b_id
                        break

            if bid:
                b = bookings.get(bid, {"booking_id": bid, "room_type": r.get("type", "single")})
                new_room = choose_best_room(b, rooms_list, blocked_rooms=blocked_rooms)
                if new_room is not None:
                    res = api_call("POST", "/assign", json_body={"booking_id": bid, "room": new_room})
                    if res is not None:
                        print(f"[NOTICE MOVE] Moved {bid} from Room {rn} -> Room {new_room}")
                        bookings.setdefault(bid, {"booking_id": bid})["room"] = new_room
                        r["occupied_by"] = None
                        for nr in rooms_list:
                            if nr["room"] == new_room:
                                nr["occupied_by"] = bid
                else:
                    print(f"[NOTICE ERROR] No free clean room to move {bid} out of Room {rn}!")
            else:
                print(f"[NOTICE ERROR] Could not find booking_id for guest '{occ}' in Room {rn}")

def main():
    print("Starting Hotel Bot...")
    after = 0
    bookings = {}            # booking_id -> booking dict
    pending_arrivals = set()
    dirty_queue = []         # list of room numbers
    repair_queue = []        # list of room numbers
    replied_messages = set()
    seen_events = set()
    assigned_bookings = set()
    repair_busy = False      # max 1
    blocked_rooms=set()
    blocked_until={}
    rooms_state = {}         # room_num -> room dict

    # Initial sync (fetches all pages of /bookings)
    bookings.update(fetch_all_bookings())

    while True:
        # 1. Check status
        status = api_call("GET", "/status")
        hotel_time_str = (status or {}).get("hotel_time")
        now_mins = time_to_minutes(hotel_time_str) if hotel_time_str else None
        if now_mins is not None:
            for rn in list(blocked_until.keys()):
                if now_mins >= blocked_until[rn]:
                    blocked_rooms.discard(rn)
                    blocked_until.pop(rn, None)
                    print(f"[NOTICE DONE] Unblocked room {rn} at {hotel_time_str}")
        if status and status.get("finished"):
            print("Hotel day has finished!")
            break

        # 2. Refresh rooms
        r_res = api_call("GET", "/rooms")
        rooms_list = r_res.get("rooms", []) if r_res else []
        for r in rooms_list:
            rn = r["room"]
            rooms_state[rn] = r
            # Queue dirty rooms that are unoccupied and not already being cleaned
            if (not r.get("clean", True)
                and r.get("occupied_by") is None
                and not r.get("cleaner_inside", False)
                and rn not in dirty_queue):
                dirty_queue.append(rn)

        # 3. Poll new events
        e_res = api_call("GET", "/events", params={"after": after})
        if e_res:
            events = e_res.get("events", [])
            after = e_res.get("next", after)
            for ev in events:
                ev_id = ev.get("event_id")
                if ev_id in seen_events:
                    continue
                seen_events.add(ev_id)

                etype = ev.get("type")
                data = ev.get("data", {})
                print(f"[EVENT {ev_id}] {etype} | {data}")

                if etype == "booking.created":
                    bid = data.get("booking_id")
                    if bid:
                        bookings[bid] = data

                elif etype == "booking.changed":
                    bid = data.get("booking_id")
                    if bid in bookings:
                        bookings[bid].update(data)
                    else:
                        bookings[bid] = data

                elif etype == "booking.cancelled":
                    bid = data.get("booking_id")
                    bookings.pop(bid, None)
                    pending_arrivals.discard(bid)
                    assigned_bookings.discard(bid)

                elif etype == "guest.arrived":
                    bid = data.get("booking_id")
                    if bid and bid not in assigned_bookings:
                        pending_arrivals.add(bid)

                elif etype == "guest.checked_out":
                    bid = data.get("booking_id")
                    rn = data.get("room")
                    bookings.pop(bid, None)
                    pending_arrivals.discard(bid)
                    assigned_bookings.discard(bid)
                    if rn and rn not in dirty_queue:
                        dirty_queue.append(rn)

                elif etype == "cleaning.finished":
                    rn = data.get("room")
                    if rn in dirty_queue:
                        dirty_queue.remove(rn)

                elif etype == "repair.finished":
                    repair_busy = False

                elif etype == "message.received":
                    mid = data.get("message_id")
                    bid = data.get("booking_id")
                    text = data.get("text", "")
                    if mid and mid not in replied_messages:
                        reply, topics, escalate, needs_repair = classify_and_reply(text)
                        res = api_call("POST", "/reply", json_body={
                            "message_id": mid,
                            "text": reply,
                            "topics": topics,
                            "escalate": escalate,
                        })
                        if res is not None:
                            replied_messages.add(mid)
                            print(f"[REPLY] {mid} -> topics={topics}, escalate={escalate}")
                        if needs_repair and bid in bookings:
                            rn = bookings[bid].get("room")
                            if rn and rn not in repair_queue:
                                if "safety" in topics:
                                    repair_queue.insert(0, rn)
                                else:
                                    repair_queue.append(rn)

                            

                elif etype == "notice":
                    text = data.get("text", "")
                    print("\n" + "=" * 60)
                    print("!!! CRITICAL NOTICE RECEIVED !!!")
                    print(text)
                    print("=" * 60 + "\n")
                    handle_notice(text, rooms_list, bookings, blocked_rooms,blocked_until)

        # 4. Assign rooms to pending arrivals
        for bid in list(pending_arrivals):
            b = bookings.get(bid)
            if not b or b.get("comment") is None:
                bookings.update(fetch_all_bookings())
                b = bookings.setdefault(bid, {"booking_id": bid, "room_type": "single"})

            room_num = choose_best_room(b, rooms_list, blocked_rooms=blocked_rooms)
            if room_num is not None:
                res = api_call("POST", "/assign", json_body={"booking_id": bid, "room": room_num})
                if res is not None:
                    print(f"[ASSIGN] Booking {bid} -> Room {room_num}")
                    bookings.setdefault(bid, {"booking_id": bid})["room"] = room_num
                    assigned_bookings.add(bid)
                    pending_arrivals.discard(bid)
                    # Mark occupied locally so next loop doesn't double-assign
                    for r in rooms_list:
                        if r["room"] == room_num:
                            r["occupied_by"] = bid
                else:
                    # Drop on persistent failure (e.g., 409 already assigned)
                    pending_arrivals.discard(bid)

        # 5. Dispatch cleaners (up to 2, counted directly from /rooms)
        actual_cleaners_busy = sum(1 for r in rooms_list if r.get("cleaner_inside", False))
        while actual_cleaners_busy < 2 and dirty_queue:
            rn = dirty_queue[0]
            r = rooms_state.get(rn)
            if not r or r.get("occupied_by") is not None or r.get("clean", False) or r.get("cleaner_inside", False):
                dirty_queue.pop(0)
                continue
            res = api_call("POST", "/clean", json_body={"room": rn})
            if res is not None:
                print(f"[CLEAN] Sent cleaner to room {rn}")
                actual_cleaners_busy += 1
                dirty_queue.pop(0)
            else:
                break

        # 6. Dispatch repair person (1 at a time)
        if not repair_busy and repair_queue:
            rn = repair_queue.pop(0)
            res = api_call("POST", "/repair", json_body={"room": rn})
            if res is not None:
                print(f"[REPAIR] Sent repair person to room {rn}")
                repair_busy = True

        time.sleep(1.5)


if __name__ == "__main__":
    main()