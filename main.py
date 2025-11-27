import os
import telebot
import random
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv('BOT_TOKEN')
bot = telebot.TeleBot(TOKEN)


games = {}

suits = ['♠', '♥', '♦', '♣']
values = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A']


def create_deck():
    return [f"{v}{s}" for v in values for s in suits]


def card_value(card):
    v = card[:-1]
    if v in ['J', 'Q', 'K']:
        return 10
    elif v == 'A':
        return 11  # можна скарэктаваць
    else:
        return int(v)


def hand_value(hand):
    total = sum(card_value(c) for c in hand)
    # карэктуем тузы
    aces = sum(1 for c in hand if c[:-1] == 'A')
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


@bot.message_handler(commands=['start'])
def start_game(message):
    user_id = message.from_user.id
    deck = create_deck()
    random.shuffle(deck)
    player = [deck.pop(), deck.pop()]
    dealer = [deck.pop(), deck.pop()]

    games[user_id] = {
        'deck': deck,
        'player': player,
        'dealer': dealer,
        'active': True
    }

    bot.reply_to(message, f"🃏 Гульня пачалася!\nВашыя карты: {', '.join(player)} (ачкоў: {hand_value(player)})\n"
                          f"Карта бота: {dealer[0]}\n\nКаманды:\n/яшчэ - ўзяць карту\n/сабе - завяршыць")


@bot.message_handler(commands=['hit'])
def hit(message):
    user_id = message.from_user.id
    game = games.get(user_id)
    if not game or not game['active']:
        bot.reply_to(message, "Спачатку пачніце гульню камандай /пачаць")
        return

    card = game['deck'].pop()
    game['player'].append(card)
    score = hand_value(game['player'])
    bot.reply_to(message, f"Вам выпала карта: {card}\nВашыя карты: {', '.join(game['player'])} (ачкоў: {score})")

    if score > 21:
        bot.reply_to(message, "💥 Перабор!")
        game['active'] = False


@bot.message_handler(commands=['stand'])
def stand(message):
    user_id = message.from_user.id
    game = games.get(user_id)
    if not game or not game['active']:
        bot.reply_to(message, "Няма актыўнай гульні. Пачніце гульню камандай /пачаць.")
        return

    player_score = hand_value(game['player'])
    dealer = game['dealer']
    deck = game['deck']

    while hand_value(dealer) < 21:
        dealer.append(deck.pop())

    dealer_score = hand_value(dealer)
    result = f"Вашыя карты: {', '.join(game['player'])} (ачкоў: {player_score})\n" \
             f"Карты бота: {', '.join(dealer)} (ачкоў: {dealer_score})\n"

    if dealer_score > 21 or player_score > dealer_score:
        result += "🎉 Вы выгулялі!"
    elif player_score == dealer_score:
        result += "🤝 Нічыя!"
    else:
        result += "😈 Бот выгуляў!"

    bot.reply_to(message, result)
    game['active'] = False


@bot.message_handler(commands=['help'])
def help_message(message):
    bot.reply_to(message, "Даступныя каманды:\n"
                          "/start – пачаць\n"
                          "/hit – яшчэ\n"
                          "/stand – сабе\n")


bot.polling(none_stop=True)
