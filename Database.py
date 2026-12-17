import sqlite3

conn = sqlite3.connect('bot_database.db')
c = conn.cursor()

c.execute('''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    voice_time INTEGER DEFAULT 0,
    coins INTEGER DEFAULT 0,
    last_bonus_time TEXT,
    stream_time INTEGER DEFAULT 0
)
''')

c.execute('''
CREATE TABLE IF NOT EXISTS isolations (
    user_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    role_ids TEXT NOT NULL,
    release_time TEXT NOT NULL
)
''')

c.execute('''
CREATE TABLE IF NOT EXISTS bots (
    bot_id INTEGER PRIMARY KEY,
    bot_name TEXT,
    voice_time INTEGER DEFAULT 0
)
''')

c.execute('''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    voice_time INTEGER DEFAULT 0,
    coins INTEGER DEFAULT 0,
    last_bonus_time TEXT,
    stream_time INTEGER DEFAULT 0,
    xp INTEGER DEFAULT 0,
    level INTEGER DEFAULT 0
)
''')

c.execute("PRAGMA table_info(users)")
columns = [column[1] for column in c.fetchall()]
if 'stream_time' not in columns:
    c.execute('ALTER TABLE users ADD COLUMN stream_time INTEGER DEFAULT 0')
if 'xp' not in columns:
    c.execute('ALTER TABLE users ADD COLUMN xp INTEGER DEFAULT 0')
if 'level' not in columns:
    c.execute('ALTER TABLE users ADD COLUMN level INTEGER DEFAULT 0')

conn.commit()


def get_user(user_id):
    c.execute('SELECT * FROM users WHERE user_id = ?', (user_id,))
    return c.fetchone()


def add_user(user_id):
    c.execute('INSERT INTO users (user_id) VALUES (?)', (user_id,))
    conn.commit()


def update_voice_time(user_id, voice_time):
    c.execute('UPDATE users SET voice_time = voice_time + ? WHERE user_id = ?', (voice_time, user_id))
    conn.commit()


def update_stream_time(user_id, stream_time):
    c.execute('UPDATE users SET stream_time = COALESCE(stream_time, 0) + ? WHERE user_id = ?', (stream_time, user_id))
    conn.commit()


def update_coins(user_id, coins):
    c.execute('UPDATE users SET coins = coins + ? WHERE user_id = ?', (coins, user_id))
    conn.commit()


def update_bonus_time(user_id, bonus_time):
    c.execute('UPDATE users SET last_bonus_time = ? WHERE user_id = ?', (bonus_time, user_id))
    conn.commit()


def get_last_bonus_time(user_id):
    c.execute('SELECT last_bonus_time FROM users WHERE user_id = ?', (user_id,))
    result = c.fetchone()
    return result[0] if result is not None else None


def get_all_users():
    c.execute('SELECT user_id, voice_time, coins, stream_time, xp, level FROM users')
    return c.fetchall()


def update_xp(user_id, xp_gain, new_level):
    c.execute('''
        UPDATE users
        SET xp = COALESCE(xp, 0) + ?, level = ?
        WHERE user_id = ?
    ''', (xp_gain, new_level, user_id))
    conn.commit()


def add_isolation(user_id, guild_id, channel_id, role_ids_json, release_time_iso):
    c.execute('''
        INSERT OR REPLACE INTO isolations (user_id, guild_id, channel_id, role_ids, release_time)
        VALUES (?, ?, ?, ?, ?)
    ''', (user_id, guild_id, channel_id, role_ids_json, release_time_iso))
    conn.commit()


def get_isolation(user_id):
    c.execute('SELECT user_id, guild_id, channel_id, role_ids, release_time FROM isolations WHERE user_id = ?',
              (user_id,))
    return c.fetchone()


def get_all_isolations():
    c.execute('SELECT user_id, guild_id, channel_id, role_ids, release_time FROM isolations')
    return c.fetchall()


def remove_isolation(user_id):
    c.execute('SELECT user_id FROM isolations WHERE user_id = ?', (user_id,))
    if c.fetchone():
        c.execute('DELETE FROM isolations WHERE user_id = ?', (user_id,))
        conn.commit()


def add_bot(bot_id, bot_name):
    c.execute('''
        INSERT INTO bots (bot_id, bot_name, voice_time)
        VALUES (?, ?, 0)
        ON CONFLICT(bot_id) DO UPDATE SET
            bot_name = excluded.bot_name
    ''', (bot_id, bot_name))
    conn.commit()


def get_bot(bot_id):
    c.execute('SELECT bot_id, bot_name, voice_time FROM bots WHERE bot_id = ?', (bot_id,))
    return c.fetchone()


def update_bot_voice_time(bot_id, voice_time, bot_name=None):
    if bot_name is not None:
        c.execute('''
            INSERT INTO bots (bot_id, bot_name, voice_time)
            VALUES (?, ?, ?)
            ON CONFLICT(bot_id) DO UPDATE SET
                voice_time = bots.voice_time + excluded.voice_time,
                bot_name = excluded.bot_name
        ''', (bot_id, bot_name, voice_time))
    else:
        c.execute('''
            INSERT INTO bots (bot_id, voice_time)
            VALUES (?, ?)
            ON CONFLICT(bot_id) DO UPDATE SET
                voice_time = bots.voice_time + excluded.voice_time
        ''', (bot_id, voice_time))
    conn.commit()


def get_all_bots():
    c.execute('SELECT bot_id, bot_name, voice_time FROM bots')
    return c.fetchall()
