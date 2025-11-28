#!/usr/bin/env python3
# coding: utf-8
"""
Telegram Blackjack (21) Bot - English texts, in-memory PNG thumbnails
- telebot-based
- persistent games in games.json
- daily logs in logs/YYYY-MM-DD.log
- inline buttons (Hit / Stand / End game / Join / Start game)
- supports single-player (private chat) and multiplayer (group lobbies)
"""

import os
import json
import random
import threading
from datetime import datetime, timezone
from io import BytesIO

import telebot
from telebot import types
from PIL import Image, ImageDraw, ImageFont
from dotenv import load_dotenv

load_dotenv()

# ---------------- CONFIG ----------------
TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("Please set BOT_TOKEN in environment or .env")

DATA_FILE = "games.json"
LOGS_DIR = "logs"
CARD_SIZE = (182, 260)  # width, height in px
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/Library/Fonts/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
]

# ---------------- SETUP ----------------
bot = telebot.TeleBot(TOKEN, parse_mode="HTML")
lock = threading.Lock()

os.makedirs(LOGS_DIR, exist_ok=True)

# ---------------- Helpers: persistence & logging ----------------

def today_filename():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d") + ".log"

def log_event(user_id, chat_id, action, detail=""):
    """Append a single-line event to today's log file (UTC)."""
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    time_str = datetime.now(timezone.utc).strftime("%H:%M:%S")
    fname = os.path.join(LOGS_DIR, f"{date_str}.log")
    line = f"[{time_str} UTC] chat:{chat_id} user:{user_id} action:{action} {detail}\n"
    try:
        with open(fname, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        # best-effort logging (don't crash bot if log fails)
        print("Failed to write log:", fname, line)

def load_data():
    if not os.path.exists(DATA_FILE):
        return {}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_data(data):
    with lock:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

games = load_data()  # key: str(chat_id) -> game object

# ---------------- Cards & game logic ----------------
SUITS = ["♠", "♥", "♦", "♣"]
VALUES = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]

def create_deck():
    return [f"{v}{s}" for v in VALUES for s in SUITS]

def card_value(card):
    v = card[:-1]
    if v in ("J", "Q", "K"):
        return 10
    if v == "A":
        return 11
    return int(v)

def hand_value(hand):
    total = sum(card_value(c) for c in hand)
    aces = sum(1 for c in hand if c[:-1] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total

# ---------------- Font helper ----------------
def find_font(size=36):
    for p in FONT_PATHS:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()

# ---------------- Generate PNG card in-memory ----------------

def generate_card_image_bytes(card, card_size=CARD_SIZE):
    """
    Generate PNG card using PNG suit icons instead of Unicode glyphs.
    """
    v = card[:-1]
    s = card[-1]

    suit_map = {
        "♠": "assets/spade.png",
        "♥": "assets/heart.png",
        "♦": "assets/diamond.png",
        "♣": "assets/club.png"
    }

    w, h = card_size
    bg = (255, 255, 255, 255)
    border = (30, 30, 30)

    im = Image.new("RGBA", (w, h), bg)
    draw = ImageDraw.Draw(im)

    # border
    try:
        draw.rounded_rectangle((4, 4, w - 5, h - 5), radius=12, outline=border, width=3)
    except:
        draw.rectangle((4, 4, w - 5, h - 5), outline=border, width=3)

    # fonts
    small_font = find_font(size=40)
    big_font = find_font(size=80)

    # load suit PNG
    suit_icon = Image.open(suit_map[s]).convert("RGBA")

    # resize suit PNG for top-left and main center
    small_suit = suit_icon.resize((36, 36))
    large_suit = suit_icon.resize((96, 96))

    # Draw value top-left
    draw.text((16, 12), v, font=small_font, fill=(20, 20, 20))

    # Draw small suit under the value
    im.paste(small_suit, (18, 60), small_suit)

    # Draw bottom-right value
    bbox = small_font.getbbox(v)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    draw.text((w - tw - 18, h - th - 22), v, font=small_font, fill=(20, 20, 20))

    # center suit icon
    im.paste(large_suit, ((w - 96) // 2, (h - 96) // 2), large_suit)

    # pack into bytes
    bio = BytesIO()
    bio.name = f"{v}_{ord(s)}.png"
    im.save(bio, format="PNG")
    bio.seek(0)

    return bio


def generate_back_image_bytes(card_size=CARD_SIZE):
    w, h = card_size
    im = Image.new("RGBA", (w, h), (30, 90, 160, 255))
    draw = ImageDraw.Draw(im)
    try:
        draw.rounded_rectangle((4, 4, w - 5, h - 5), radius=12, outline=(0, 0, 0), width=3)
    except Exception:
        draw.rectangle((4, 4, w - 5, h - 5), outline=(0,0,0), width=3)
    f = find_font(size=28)
    txt = "BACK"
    bbox = f.getbbox(txt)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    draw.text(((w - tw) / 2, (h - th) / 2), txt, font=f, fill=(255,255,255))
    bio = BytesIO()
    bio.name = "back.png"
    im.save(bio, format="PNG")
    bio.seek(0)
    return bio

# ---------------- Utilities for sending hands ----------------

def send_hand_images(chat_id, hand, caption=None, hide_first=False, reply_to=None):
    """
    Send a group of card images as a media group or a single photo.
    Images are generated in-memory. If hide_first=True, the first card shows BACK.
    """
    files = []
    medias = []
    try:
        for i, card in enumerate(hand):
            if i == 0 and hide_first:
                bio = generate_back_image_bytes()
            else:
                bio = generate_card_image_bytes(card)
            # telebot can accept BytesIO in InputMediaPhoto
            files.append(bio)
            medias.append(types.InputMediaPhoto(bio))
        # If single image, send as photo with caption
        if len(medias) == 1:
            bio = files[0]
            bot.send_photo(chat_id, bio, caption=caption, reply_to_message_id=reply_to)
        else:
            # send media group (album)
            bot.send_media_group(chat_id, medias)
            if caption:
                bot.send_message(chat_id, caption, reply_to_message_id=reply_to)
    finally:
        # close BytesIO objects
        for f in files:
            try:
                f.close()
            except Exception:
                pass

# ---------------- Game constructors ----------------

def new_singleplayer_game(chat_id, user):
    deck = create_deck()
    random.shuffle(deck)
    player_hand = [deck.pop(), deck.pop()]
    dealer_hand = [deck.pop(), deck.pop()]
    game = {
        "type": "single",
        "chat_id": chat_id,
        "host": user["id"],
        "players": {
            str(user["id"]): {
                "id": user["id"],
                "name": user.get("username") or user.get("first_name"),
                "hand": player_hand
            }
        },
        "dealer": dealer_hand,
        "deck": deck,
        "active": True,
        "turn_order": [str(user["id"])],
        "turn_index": 0,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    return game

def new_multiplayer_lobby(chat_id, host_user):
    deck = create_deck()
    random.shuffle(deck)
    game = {
        "type": "multi",
        "chat_id": chat_id,
        "host": host_user["id"],
        "players": {},
        "dealer": [],
        "deck": deck,
        "active": False,
        "turn_order": [],
        "turn_index": 0,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    return game

def deal_initial_to_player(game, player_id):
    deck = game["deck"]
    p = game["players"][player_id]
    p["hand"] = [deck.pop(), deck.pop()]

# ---------------- Inline keyboards (English labels) ----------------

def game_keyboard(chat_id, user_id):
    kb = types.InlineKeyboardMarkup()
    kb.row(types.InlineKeyboardButton("🎴 Hit", callback_data=f"hit|{chat_id}|{user_id}"),
           types.InlineKeyboardButton("🛑 Stand", callback_data=f"stand|{chat_id}|{user_id}"))
    kb.row(types.InlineKeyboardButton("🔚 End game", callback_data=f"end|{chat_id}|{user_id}"))
    return kb

def lobby_keyboard(chat_id, user_id):
    kb = types.InlineKeyboardMarkup()
    kb.row(types.InlineKeyboardButton("➕ Join", callback_data=f"join|{chat_id}|{user_id}"),
           types.InlineKeyboardButton("🚀 Start game", callback_data=f"start|{chat_id}|{user_id}"))
    kb.row(types.InlineKeyboardButton("🔚 Cancel lobby", callback_data=f"cancel|{chat_id}|{user_id}"))
    return kb

# ---------------- Command handlers (English) ----------------
@bot.message_handler(commands=["start", "newgame"])
def cmd_start(m):
    chat_id = str(m.chat.id)
    user = {
        "id": m.from_user.id,
        "username": m.from_user.username,
        "first_name": m.from_user.first_name
    }

    print("DEBUG: start handler entered")
    bot.send_message(m.chat.id, "HELLO")

    try:
        print("DEBUG: creating new game")
        with lock:
            games[chat_id] = new_singleplayer_game(chat_id, user)
            print("DEBUG: game returned OK")

        print("DEBUG: calling save_data")
        save_data(games)
        print("DEBUG: save_data OK")

    except Exception as e:
        import traceback
        print("ERROR in new_singleplayer_game block:")
        traceback.print_exc()
        return

    try:
        g = games[chat_id]
        print("DEBUG: game object:", g)
    except Exception as e:
        print("ERROR accessing games[chat_id]:", e)
        return

    try:
        player_id = str(user["id"])
        print("DEBUG: player hand:", g["players"][player_id]["hand"])
        print("DEBUG: dealer hand:", g["dealer"])
        hv = hand_value(g["players"][player_id]["hand"])
        print("DEBUG: hand_value OK:", hv)
    except Exception as e:
        print("ERROR in hand_value or accessing hands:", e)
        return

    try:
        print("DEBUG: calling send_hand_images for player")
        send_hand_images(
            m.chat.id,
            g["players"][player_id]["hand"],
            caption=f"Your hand. Score: {hv}",
            reply_to=m.message_id
        )
        print("DEBUG: after first send_hand_images")
    except Exception as e:
        print("ERROR sending player cards:", e)
        return

    try:
        print("DEBUG: sending dealer first card")
        send_hand_images(
            m.chat.id,
            [g["dealer"][0]],
            caption="Dealer's visible card:",
            reply_to=m.message_id
        )
        print("DEBUG: after sending dealer card")
    except Exception as e:
        print("ERROR sending dealer card:", e)
        return

    try:
        bot.send_message(
            m.chat.id,
            "Make your move.",
            reply_markup=game_keyboard(chat_id, user["id"])
        )
        print("DEBUG: message with keyboard OK")
    except Exception as e:
        print("ERROR sending keyboard:", e)

# @bot.message_handler(commands=["start", "newgame"])
# def cmd_start(m):
#     chat_id = str(m.chat.id)
#     user = {"id": m.from_user.id, "username": m.from_user.username, "first_name": m.from_user.first_name}
#
#     print("DEBUG: start handler entered")
#
#     # Проверяем файлы
#     print("DEBUG: assets exists:", os.path.exists("assets"))
#     print("DEBUG: spade:", os.path.exists("assets/spade.png"))
#     print("DEBUG: heart:", os.path.exists("assets/heart.png"))
#     print("DEBUG: diamond:", os.path.exists("assets/diamond.png"))
#     print("DEBUG: club:", os.path.exists("assets/club.png"))
#
#     bot.send_message(m.chat.id, "HELLO")
#     if m.chat.type == "private":
#         # singleplayer
#         with lock:
#             games[chat_id] = new_singleplayer_game(chat_id, user)
#             save_data(games)
#         log_event(user["id"], chat_id, "start_single", f"user:{user['id']}")
#         g = games[chat_id]
#         # send player's hand and dealer's visible card
#         print("DEBUG HAND:", g["players"][str(user["id"])]["hand"])
#         send_hand_images(m.chat.id, g["players"][str(user["id"])]["hand"],
#                          caption=f"Here are your cards! Your current score is {hand_value(g['players'][str(user['id'])]['hand'])}.",
#                          reply_to=m.message_id)
#         print("DEBUG DEALER:", g["dealer"])
#         send_hand_images(m.chat.id, [g["dealer"][0]],
#                          caption="Dealer's visible card:", reply_to=m.message_id)
#         bot.send_message(m.chat.id, "Make your move: use the buttons or the commands /hit and /stand.",
#                          reply_markup=game_keyboard(chat_id, user["id"]))
#     else:
#         # group lobby
#         with lock:
#             if chat_id in games:
#                 bot.send_message(m.chat.id, "A game or lobby already exists in this chat. Use the existing buttons or /status.")
#                 return
#             games[chat_id] = new_multiplayer_lobby(chat_id, user)
#             save_data(games)
#         log_event(user["id"], chat_id, "create_lobby")
#         bot.send_message(m.chat.id,
#                          f"Lobby created by {user.get('username') or user.get('first_name')}. Click <b>Join</b> to participate. The host can start the game when ready.",
#                          reply_markup=lobby_keyboard(chat_id, user["id"]))

@bot.message_handler(commands=["status"])
def cmd_status(m):
    chat_id = str(m.chat.id)
    g = games.get(chat_id)
    if not g:
        bot.reply_to(m, "There is no active game or lobby in this chat.")
        return
    if g["type"] == "single":
        pid = str(m.from_user.id)
        p = g["players"].get(pid)
        if not p:
            bot.reply_to(m, "You are not part of the current private game. Use /start to begin a new game.")
            return
        bot.reply_to(m, f"Your cards: {', '.join(p['hand'])} (score {hand_value(p['hand'])})")
    else:
        players = [p["name"] for p in g["players"].values()]
        bot.reply_to(m, f"Lobby: host={g.get('host')}, players={players}, active={g['active']}")

@bot.message_handler(commands=["join"])
def cmd_join(m):
    chat_id = str(m.chat.id)
    if m.chat.type == "private":
        bot.reply_to(m, "In private chat use /start to play solo.")
        return
    g = games.get(chat_id)
    if not g or g["type"] != "multi":
        bot.reply_to(m, "No active lobby. The host should create one using /start")
        return
    uid = str(m.from_user.id)
    if uid in g["players"]:
        bot.reply_to(m, "You are already in the lobby.")
        return
    g["players"][uid] = {"id": m.from_user.id, "name": m.from_user.username or m.from_user.first_name, "hand": []}
    save_data(games)
    log_event(m.from_user.id, chat_id, "join_lobby")
    bot.reply_to(m, "You joined the lobby. The host can start the game when ready.")

# ---------------- Callback handler (inline buttons) ----------------

@bot.callback_query_handler(func=lambda call: True)
def cb_handler(call):
    # format: action|chat_id|user_id
    data = call.data.split("|")
    action = data[0]
    chat_id = data[1]
    caller_id = str(call.from_user.id)

    g = games.get(chat_id)

    # JOIN (lobby)
    if action == "join":
        if not g or g.get("type") != "multi":
            bot.answer_callback_query(call.id, "No active lobby.")
            return
        if caller_id in g["players"]:
            bot.answer_callback_query(call.id, "You are already in the lobby.")
            return
        g["players"][caller_id] = {"id": int(caller_id), "name": call.from_user.username or call.from_user.first_name, "hand": []}
        save_data(games)
        log_event(call.from_user.id, chat_id, "join_cb")
        bot.answer_callback_query(call.id, "You joined the lobby.")
        try:
            bot.edit_message_text(chat_id=int(chat_id),
                                  message_id=call.message.message_id,
                                  text=f"Players: {', '.join(p['name'] for p in g['players'].values())}",
                                  reply_markup=lobby_keyboard(chat_id, g["host"]))
        except Exception:
            pass
        return

    # START (host starts multi game)
    if action == "start":
        if not g:
            bot.answer_callback_query(call.id, "No lobby.")
            return
        if str(call.from_user.id) != str(g["host"]):
            bot.answer_callback_query(call.id, "Only the host can start the game.")
            return
        if not g["players"]:
            bot.answer_callback_query(call.id, "No players in the lobby.")
            return
        # deal initial
        for pid in list(g["players"].keys()):
            deal_initial_to_player(g, pid)
        g["dealer"] = [g["deck"].pop(), g["deck"].pop()]
        g["active"] = True
        g["turn_order"] = list(g["players"].keys())
        g["turn_index"] = 0
        save_data(games)
        log_event(call.from_user.id, chat_id, "start_game_multi", f"players:{list(g['players'].keys())}")
        bot.answer_callback_query(call.id, "Game started!")
        host_names = ", ".join(p["name"] for p in g["players"].values())
        bot.send_message(int(chat_id), f"Game started! Players: {host_names}. It's {g['players'][g['turn_order'][0]]['name']}'s turn.")
        # send each player's hand privately
        for pid, p in g["players"].items():
            try:
                send_hand_images(int(pid), p["hand"], caption=f"Here are your starting cards. Your score is {hand_value(p['hand'])}.")
            except Exception:
                bot.send_message(int(chat_id), f"Couldn't send private hand to {p['name']}. They may not have initiated a chat with the bot.")
        return

    # IN-GAME ACTIONS: hit / stand / end
    if action in ("hit", "stand", "end"):
        if not g or not g.get("active"):
            bot.answer_callback_query(call.id, "No active game / your action is not available.")
            return

        # Singleplayer flow
        if g["type"] == "single":
            pid = str(call.from_user.id)
            player = g["players"].get(pid)
            if not player:
                bot.answer_callback_query(call.id, "You are not part of this game.")
                return
            if action == "hit":
                card = g["deck"].pop()
                player["hand"].append(card)
                save_data(games)
                score = hand_value(player["hand"])
                log_event(call.from_user.id, chat_id, "hit_single", f"card:{card} score:{score}")
                send_hand_images(call.message.chat.id, [card], caption=f"You drew: {card}")
                send_hand_images(call.message.chat.id, player["hand"], caption=f"Here are your cards. Your current score is {score}.")
                if score > 21:
                    g["active"] = False
                    save_data(games)
                    bot.send_message(call.message.chat.id, "💥 Bust! You lost.")
                bot.answer_callback_query(call.id, "Card dealt.")
                return

            if action == "stand":
                player_score = hand_value(player["hand"])
                dealer = g["dealer"]
                while hand_value(dealer) < 17:
                    dealer.append(g["deck"].pop())
                dealer_score = hand_value(dealer)
                g["active"] = False
                save_data(games)
                log_event(call.from_user.id, chat_id, "stand_single", f"{player_score}_vs_{dealer_score}")
                send_hand_images(call.message.chat.id, player["hand"], caption=f"Your cards — score: {player_score}")
                send_hand_images(call.message.chat.id, dealer, caption=f"Dealer's cards — score: {dealer_score}")
                if dealer_score > 21 or player_score > dealer_score:
                    bot.send_message(call.message.chat.id, "🎉 You win!")
                elif dealer_score == player_score:
                    bot.send_message(call.message.chat.id, "🤝 It's a tie!")
                else:
                    bot.send_message(call.message.chat.id, "😈 Dealer wins!")
                bot.answer_callback_query(call.id, "Game finished.")
                return

            if action == "end":
                g["active"] = False
                save_data(games)
                log_event(call.from_user.id, chat_id, "end_single")
                bot.send_message(call.message.chat.id, "Game ended. Use /start to play again.")
                bot.answer_callback_query(call.id, "Game ended.")
                return

        # Multiplayer flow
        else:
            # validate turn
            current_pid = g["turn_order"][g["turn_index"]]
            if caller_id != current_pid:
                bot.answer_callback_query(call.id, "It's another player's turn.")
                return
            player = g["players"][caller_id]

            if action == "hit":
                card = g["deck"].pop()
                player["hand"].append(card)
                save_data(games)
                score = hand_value(player["hand"])
                log_event(call.from_user.id, chat_id, "hit_multi", f"card:{card} score:{score}")
                try:
                    send_hand_images(int(caller_id), [card], caption=f"You drew: {card}")
                    send_hand_images(int(caller_id), player["hand"], caption=f"Your current score is {score}.")
                except Exception:
                    bot.send_message(int(chat_id), f"{player['name']} drew a card (private message failed).")
                if score > 21:
                    bot.send_message(int(chat_id), f"{player['name']} busted ({score}) and is out.")
                    log_event(call.from_user.id, chat_id, "bust_multi", f"score:{score}")
                    idx = g["turn_order"].index(caller_id)
                    g["turn_order"].pop(idx)
                    if g["turn_index"] >= len(g["turn_order"]):
                        g["turn_index"] = 0
                    if not g["turn_order"]:
                        g["active"] = False
                        bot.send_message(int(chat_id), "All players busted. Game over.")
                    save_data(games)
                bot.answer_callback_query(call.id, "Card dealt.")
                return

            if action == "stand":
                player_score = hand_value(player["hand"])
                log_event(call.from_user.id, chat_id, "stand_multi", f"score:{player_score}")
                bot.send_message(int(chat_id), f"{player['name']} finished their turn with {player_score} points.")
                # advance turn
                g["turn_index"] += 1
                if g["turn_index"] >= len(g["turn_order"]):
                    # all players finished - dealer plays and compare
                    dealer = g["dealer"]
                    while hand_value(dealer) < 17:
                        dealer.append(g["deck"].pop())
                    dealer_score = hand_value(dealer)
                    results = []
                    for pid in list(g["players"].keys()):
                        p = g["players"][pid]
                        ps = hand_value(p["hand"])
                        if ps > 21:
                            res = "Busted"
                        elif dealer_score > 21 or ps > dealer_score:
                            res = "Won"
                        elif ps == dealer_score:
                            res = "Tie"
                        else:
                            res = "Lost"
                        results.append(f"{p['name']}: {ps} vs dealer {dealer_score} — {res}")
                    bot.send_message(int(chat_id), "Results:\n" + "\n".join(results))
                    send_hand_images(int(chat_id), dealer, caption=f"Dealer's cards — score: {dealer_score}")
                    g["active"] = False
                    save_data(games)
                    bot.answer_callback_query(call.id, "Game finished.")
                    return
                else:
                    next_pid = g["turn_order"][g["turn_index"]]
                    bot.send_message(int(chat_id), f"It's {g['players'][next_pid]['name']}'s turn.")
                    save_data(games)
                    bot.answer_callback_query(call.id, "Turn finished. Next player.")
                    return

            if action == "end":
                if str(call.from_user.id) != str(g.get("host")):
                    bot.answer_callback_query(call.id, "Only the host can end the game.")
                    return
                g["active"] = False
                save_data(games)
                log_event(call.from_user.id, chat_id, "end_multi")
                bot.send_message(int(chat_id), "Game forcefully ended by the host.")
                bot.answer_callback_query(call.id, "Game ended.")
                return

    bot.answer_callback_query(call.id, "Unknown command.")

# ---------------- Convenience text commands (private) ----------------

@bot.message_handler(commands=["hit"])
def cmd_hit(m):
    if m.chat.type != "private":
        bot.reply_to(m, "In groups, please use the inline buttons.")
        return
    chat_id = str(m.chat.id)
    g = games.get(chat_id)
    if not g or not g.get("active"):
        bot.reply_to(m, "No active game. Use /start to create one.")
        return
    pid = str(m.from_user.id)
    player = g["players"].get(pid)
    if not player:
        bot.reply_to(m, "You are not part of this game.")
        return
    # give card
    card = g["deck"].pop()
    player["hand"].append(card)
    save_data(games)
    score = hand_value(player["hand"])
    log_event(m.from_user.id, chat_id, "hit_cmd", f"card:{card} score:{score}")
    send_hand_images(m.chat.id, [card], caption=f"You drew: {card}")
    send_hand_images(m.chat.id, player["hand"], caption=f"Here are your cards. Your current score is {score}.")
    if score > 21:
        g["active"] = False
        save_data(games)
        bot.send_message(m.chat.id, "💥 Bust! You lost.")

@bot.message_handler(commands=["stand"])
def cmd_stand(m):
    if m.chat.type != "private":
        bot.reply_to(m, "In groups, please use the inline buttons.")
        return
    chat_id = str(m.chat.id)
    g = games.get(chat_id)
    if not g or not g.get("active"):
        bot.reply_to(m, "No active game.")
        return
    pid = str(m.from_user.id)
    player = g["players"].get(pid)
    if not player:
        bot.reply_to(m, "You are not part of this game.")
        return
    player_score = hand_value(player["hand"])
    dealer = g["dealer"]
    while hand_value(dealer) < 17:
        dealer.append(g["deck"].pop())
    dealer_score = hand_value(dealer)
    g["active"] = False
    save_data(games)
    log_event(m.from_user.id, chat_id, "stand_cmd", f"{player_score}_vs_{dealer_score}")
    send_hand_images(m.chat.id, player["hand"], caption=f"Your cards — score: {player_score}")
    send_hand_images(m.chat.id, dealer, caption=f"Dealer's cards — score: {dealer_score}")
    if dealer_score > 21 or player_score > dealer_score:
        bot.send_message(m.chat.id, "🎉 You win!")
    elif dealer_score == player_score:
        bot.send_message(m.chat.id, "🤝 It's a tie!")
    else:
        bot.send_message(m.chat.id, "😈 Dealer wins!")

@bot.message_handler(commands=["endgame"])
def cmd_endgame(m):
    chat_id = str(m.chat.id)
    g = games.get(chat_id)
    if not g:
        bot.reply_to(m, "No active game.")
        return
    if m.chat.type == "private":
        pid = str(m.from_user.id)
        if pid in g["players"]:
            g["active"] = False
            save_data(games)
            bot.reply_to(m, "Game ended.")
            log_event(m.from_user.id, chat_id, "end_cmd_private")
            return
    else:
        if str(m.from_user.id) == str(g.get("host")):
            g["active"] = False
            save_data(games)
            bot.reply_to(m, "Game ended by host.")
            log_event(m.from_user.id, chat_id, "end_cmd_group_host")
            return
        else:
            bot.reply_to(m, "Only the host can end the game.")
            return

@bot.message_handler(commands=["help"])
def cmd_help(m):
    bot.reply_to(m,
                 "Commands:\n"
                 "/start — in private: start single-player; in group: create lobby\n"
                 "/newgame — alias for /start\n"
                 "/join — (in group) join the lobby\n"
                 "/status — show lobby/game status\n"
                 "/hit — (in private) take a card (or use buttons)\n"
                 "/stand — (in private) finish your turn (or use buttons)\n"
                 "/endgame — end the current game\n\n"
                 "Using inline buttons is recommended for group games.")

# ---------------- Run bot ----------------

if __name__ == "__main__":
    print("Bot started...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)
