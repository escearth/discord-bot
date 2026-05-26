import discord
from discord import app_commands
from discord.ext import commands
from datetime import timedelta, datetime
from config import TOKEN
import json
import os
import asyncio

# Try to import music dependencies
try:
    import yt_dlp
    MUSIC_ENABLED = True
except ImportError:
    MUSIC_ENABLED = False
    print("⚠️  yt-dlp not installed. Music features disabled.")
    print("   Install with: pip install yt-dlp")

# Bot setup
intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.presences = True
intents.voice_states = True

bot = commands.Bot(command_prefix='/', intents=intents)

# File paths for persistent storage
DATA_DIR = "bot_data"
LEVELS_FILE = f"{DATA_DIR}/levels.json"
LOGS_FILE = f"{DATA_DIR}/logs.json"
COMMANDS_FILE = f"{DATA_DIR}/custom_commands.json"
WARNINGS_FILE = f"{DATA_DIR}/warnings.json"
JOIN_ROLES_FILE = f"{DATA_DIR}/join_roles.json"
REACTION_ROLES_FILE = f"{DATA_DIR}/reaction_roles.json"
AUTOMOD_CONFIG_FILE = f"{DATA_DIR}/automod_config.json"

# Create data directory if it doesn't exist
os.makedirs(DATA_DIR, exist_ok=True)

# Configuration
BAD_WORDS = ["badword1", "badword2", "spam", "scam"]
SPAM_THRESHOLD = 5
SPAM_INTERVAL = 5
XP_PER_MESSAGE = 10
XP_PER_LEVEL = 100
LOG_CHANNEL_NAME = "mod-logs"

# Auto-moderation settings
CAPS_THRESHOLD = 0.7  # 70% caps = warning
CAPS_MIN_LENGTH = 10  # Minimum message length to check caps
MENTION_SPAM_LIMIT = 5  # Max mentions per message
LINK_WHITELIST = ["discord.gg", "youtube.com", "youtu.be"]  # Allowed links
MAX_EMOJIS = 10  # Max emojis per message
DUPLICATE_MESSAGE_COUNT = 3  # Same message X times = spam
DUPLICATE_MESSAGE_TIME = 60  # Within X seconds

# Anti-spam tracking
user_message_times = {}
user_message_history = {}  # Track duplicate messages
auto_mod_violations = {}  # Track violations per user

# Music player queue
music_queues = {}  # {guild_id: [songs]}

# ==================== MUSIC PLAYER SYSTEM ====================

import os  # ← Make sure this is at top of file

if MUSIC_ENABLED:
    ytdl_format_options = {
        'format': 'bestaudio[ext=m4a]/bestaudio[ext=mp4]/bestaudio/best',
        'extractaudio': True,
        'audioformat': 'mp3',
        'outtmpl': '%(extractor)s-%(id)s-%(title)s.%(ext)s',
        'restrictfilenames': True,
        'noplaylist': True,
        'nocheckcertificate': True,
        'ignoreerrors': False,
        'logtostderr': False,
        'quiet': True,
        'no_warnings': True,
        'default_search': 'ytsearch',
        'source_address': '0.0.0.0',
        'cookies': os.path.abspath('cookies.txt'),  # ✅ THIS WORKS (CLI proved it)
        'age_limit': None,
        'geo_bypass': True,
        'postprocessors': [{         
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
    }

    ffmpeg_options = {
        'options': '-vn',
        'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5'
    }

    ytdl = yt_dlp.YoutubeDL(ytdl_format_options)

    class YTDLSource(discord.PCMVolumeTransformer):
        def __init__(self, source, *, data, volume=0.5):
            super().__init__(source, volume)
            self.data = data
            self.title = data.get('title')
            self.url = data.get('url')
            self.duration = data.get('duration')

        @classmethod
        async def from_url(cls, url, *, loop=None, stream=True):
            loop = loop or asyncio.get_event_loop()
            data = await loop.run_in_executor(None, lambda: ytdl.extract_info(url, download=not stream))

            if 'entries' in data:
                data = data['entries'][0]

            filename = data['url'] if stream else ytdl.prepare_filename(data)
            return cls(discord.FFmpegPCMAudio(filename, **ffmpeg_options), data=data)

    @bot.tree.command(name="join", description="Bot joins your voice channel")
    async def join(interaction: discord.Interaction):
        """Join voice channel"""
        # Defer the response immediately to prevent timeout
        await interaction.response.defer()
        
        if not interaction.user.voice:
            await interaction.followup.send("❌ You need to be in a voice channel!", ephemeral=True)
            return

        channel = interaction.user.voice.channel
        
        try:
            if interaction.guild.voice_client:
                await interaction.guild.voice_client.move_to(channel)
                await interaction.followup.send(f"✅ Moved to {channel.mention}")
            else:
                await channel.connect(timeout=60.0, reconnect=True)
                await interaction.followup.send(f"✅ Joined {channel.mention}")
        except asyncio.TimeoutError:
            await interaction.followup.send("❌ Connection timed out. Please try again.", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Error: {str(e)}", ephemeral=True)

    @bot.tree.command(name="leave", description="Bot leaves the voice channel")
    async def leave(interaction: discord.Interaction):
        """Leave voice channel"""
        if not interaction.guild.voice_client:
            await interaction.response.send_message("❌ I'm not in a voice channel!", ephemeral=True)
            return

        guild_id = str(interaction.guild.id)
        if guild_id in music_queues:
            music_queues[guild_id] = []
        
        await interaction.guild.voice_client.disconnect()
        await interaction.response.send_message("✅ Left voice channel and cleared queue")

    @bot.tree.command(name="play", description="Play a song from YouTube")
    @app_commands.describe(query="YouTube URL or search query")
    async def play(interaction: discord.Interaction, query: str):
        """Play a song"""
        if not interaction.user.voice:
            await interaction.response.send_message("❌ You need to be in a voice channel!", ephemeral=True)
            return

        if not interaction.guild.voice_client:
            await interaction.user.voice.channel.connect()

        guild_id = str(interaction.guild.id)
        if guild_id not in music_queues:
            music_queues[guild_id] = []

        await interaction.response.defer()

        try:
            player = await YTDLSource.from_url(query, loop=bot.loop, stream=True)
            music_queues[guild_id].append(player)

            if not interaction.guild.voice_client.is_playing():
                await play_next(interaction)
            else:
                embed = discord.Embed(
                    title="Added to Queue 🎵",
                    description=f"**{player.title}**",
                    color=discord.Color.green()
                )
                embed.add_field(name="Position in Queue", value=str(len(music_queues[guild_id])))
                await interaction.followup.send(embed=embed)
        except Exception as e:
            await interaction.followup.send(f"❌ Error: {str(e)}")

    async def play_next(interaction):
        """Play the next song in queue"""
        guild_id = str(interaction.guild.id)
        
        if guild_id not in music_queues or not music_queues[guild_id]:
            return
        
        if not interaction.guild.voice_client:
            return

        player = music_queues[guild_id].pop(0)
        
        def after_playing(error):
            if error:
                print(f"Player error: {error}")
            coro = play_next(None)
            fut = asyncio.run_coroutine_threadsafe(coro, bot.loop)
            try:
                fut.result()
            except:
                pass

        interaction.guild.voice_client.play(player, after=after_playing)
        
        embed = discord.Embed(
            title="Now Playing 🎵",
            description=f"**{player.title}**",
            color=discord.Color.green()
        )
        if player.duration:
            mins = player.duration // 60
            secs = player.duration % 60
            embed.add_field(name="Duration", value=f"{mins}:{secs:02d}")
        
        try:
            await interaction.followup.send(embed=embed)
        except:
            await interaction.channel.send(embed=embed)

    @bot.tree.command(name="pause", description="Pause the current song")
    async def pause(interaction: discord.Interaction):
        """Pause current song"""
        if interaction.guild.voice_client and interaction.guild.voice_client.is_playing():
            interaction.guild.voice_client.pause()
            await interaction.response.send_message("⏸️ Paused")
        else:
            await interaction.response.send_message("❌ Nothing is playing!", ephemeral=True)

    @bot.tree.command(name="resume", description="Resume the paused song")
    async def resume(interaction: discord.Interaction):
        """Resume paused song"""
        if interaction.guild.voice_client and interaction.guild.voice_client.is_paused():
            interaction.guild.voice_client.resume()
            await interaction.response.send_message("▶️ Resumed")
        else:
            await interaction.response.send_message("❌ Nothing is paused!", ephemeral=True)

    @bot.tree.command(name="skip", description="Skip the current song")
    async def skip(interaction: discord.Interaction):
        """Skip current song"""
        if interaction.guild.voice_client and interaction.guild.voice_client.is_playing():
            interaction.guild.voice_client.stop()
            await interaction.response.send_message("⏭️ Skipped")
        else:
            await interaction.response.send_message("❌ Nothing is playing!", ephemeral=True)

    @bot.tree.command(name="queue", description="Show the music queue")
    async def queue_cmd(interaction: discord.Interaction):
        """Show music queue"""
        guild_id = str(interaction.guild.id)
        
        if guild_id not in music_queues or not music_queues[guild_id]:
            await interaction.response.send_message("❌ Queue is empty!", ephemeral=True)
            return

        embed = discord.Embed(
            title="🎵 Music Queue",
            color=discord.Color.blue()
        )
        
        for idx, player in enumerate(music_queues[guild_id][:10], 1):  # Show first 10
            embed.add_field(
                name=f"{idx}. {player.title}",
                value="━━━━━━━━━━",
                inline=False
            )
        
        if len(music_queues[guild_id]) > 10:
            embed.set_footer(text=f"And {len(music_queues[guild_id]) - 10} more songs...")
        
        await interaction.response.send_message(embed=embed)

    @bot.tree.command(name="volume", description="Change the volume")
    @app_commands.describe(volume="Volume level (0-100)")
    async def volume(interaction: discord.Interaction, volume: int):
        """Change volume"""
        if not interaction.guild.voice_client:
            await interaction.response.send_message("❌ Not connected to voice!", ephemeral=True)
            return

        if volume < 0 or volume > 100:
            await interaction.response.send_message("❌ Volume must be between 0 and 100!", ephemeral=True)
            return

        if interaction.guild.voice_client.source:
            interaction.guild.voice_client.source.volume = volume / 100
        
        await interaction.response.send_message(f"🔊 Volume set to {volume}%")

    @bot.tree.command(name="nowplaying", description="Show the currently playing song")
    async def nowplaying(interaction: discord.Interaction):
        """Show current song"""
        if not interaction.guild.voice_client or not interaction.guild.voice_client.is_playing():
            await interaction.response.send_message("❌ Nothing is playing!", ephemeral=True)
            return

        if hasattr(interaction.guild.voice_client.source, 'title'):
            embed = discord.Embed(
                title="Now Playing 🎵",
                description=f"**{interaction.guild.voice_client.source.title}**",
                color=discord.Color.green()
            )
            await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message("❌ Unable to get current song info", ephemeral=True)

    @bot.tree.command(name="clear", description="Clear the music queue")
    async def clear_queue(interaction: discord.Interaction):
        """Clear music queue"""
        guild_id = str(interaction.guild.id)
        
        if guild_id in music_queues:
            count = len(music_queues[guild_id])
            music_queues[guild_id] = []
            await interaction.response.send_message(f"✅ Cleared {count} songs from queue")
        else:
            await interaction.response.send_message("❌ Queue is already empty!", ephemeral=True)

else:
    # Music disabled - create placeholder commands that inform users
    @bot.tree.command(name="play", description="Play music (currently unavailable)")
    async def play_disabled(interaction: discord.Interaction, query: str):
        await interaction.response.send_message(
            "❌ Music features are disabled!\n"
            "**Reason:** yt-dlp or FFmpeg not installed\n\n"
            "**To enable music:**\n"
            "1. Install yt-dlp: `pip install yt-dlp`\n"
            "2. Install FFmpeg\n"
            "3. Restart the bot",
            ephemeral=True
        )

# ==================== DATA PERSISTENCE ====================

def load_data(filepath, default=None):
    """Load data from JSON file"""
    if default is None:
        default = {}
    try:
        if os.path.exists(filepath):
            with open(filepath, 'r') as f:
                return json.load(f)
    except:
        pass
    return default

def save_data(filepath, data):
    """Save data to JSON file"""
    try:
        with open(filepath, 'w') as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print(f"Error saving data: {e}")

# Load all data on startup
user_levels = load_data(LEVELS_FILE)
mod_logs = load_data(LOGS_FILE, [])
custom_commands = load_data(COMMANDS_FILE)
warned_users = load_data(WARNINGS_FILE)
join_roles = load_data(JOIN_ROLES_FILE)  # {guild_id: [role_ids]}
reaction_roles = load_data(REACTION_ROLES_FILE)  # {message_id: {emoji: role_id}}
automod_config = load_data(AUTOMOD_CONFIG_FILE, {
    "spam": True,
    "caps": True,
    "mentions": True,
    "links": True,
    "emojis": True,
    "duplicates": True,
    "invites": True,
    "badwords": True
})

# ==================== LEVELING SYSTEM ====================

# ==================== AUTO-MODERATION SYSTEM ====================

async def check_auto_moderation(message):
    """Enhanced auto-moderation checks"""
    user_id = str(message.author.id)
    content = message.content
    violations = []
    
    # Initialize violation tracking
    if user_id not in auto_mod_violations:
        auto_mod_violations[user_id] = {"count": 0, "last_violation": None}
    
    # 1. Bad words filter
    if automod_config.get("badwords", True):
        for word in BAD_WORDS:
            if word.lower() in content.lower():
                violations.append("Inappropriate language")
                break
    
    # 2. Excessive caps check
    if automod_config.get("caps", True):
        if len(content) >= CAPS_MIN_LENGTH:
            caps_count = sum(1 for c in content if c.isupper())
            caps_ratio = caps_count / len(content)
            if caps_ratio >= CAPS_THRESHOLD:
                violations.append("Excessive caps")
    
    # 3. Mention spam check
    if automod_config.get("mentions", True):
        mentions = len(message.mentions)
        if mentions > MENTION_SPAM_LIMIT:
            violations.append(f"Mention spam ({mentions} mentions)")
    
    # 4. Link spam check (if not whitelisted)
    if automod_config.get("links", True):
        if "http://" in content.lower() or "https://" in content.lower():
            is_whitelisted = any(domain in content.lower() for domain in LINK_WHITELIST)
            if not is_whitelisted:
                violations.append("Suspicious link")
    
    # 5. Emoji spam check
    if automod_config.get("emojis", True):
        emoji_count = sum(content.count(emoji) for emoji in ['😀', '😁', '😂', '🤣', '😃', '😄', '😅', '😆', '😉', '😊'])
        emoji_count += content.count(':') // 2  # Custom emojis
        if emoji_count > MAX_EMOJIS:
            violations.append(f"Emoji spam ({emoji_count} emojis)")
    
    # 6. Duplicate message spam
    if automod_config.get("duplicates", True):
        if user_id not in user_message_history:
            user_message_history[user_id] = []
        
        current_time = datetime.now()
        user_message_history[user_id].append({"content": content, "time": current_time})
        
        # Clean old messages
        user_message_history[user_id] = [
            msg for msg in user_message_history[user_id]
            if (current_time - msg["time"]).total_seconds() < DUPLICATE_MESSAGE_TIME
        ]
        
        # Check for duplicates
        duplicate_count = sum(1 for msg in user_message_history[user_id] if msg["content"] == content)
        if duplicate_count >= DUPLICATE_MESSAGE_COUNT:
            violations.append("Duplicate message spam")
    
    # 7. Invite links check
    if automod_config.get("invites", True):
        if "discord.gg/" in content.lower() and "discord.gg" not in LINK_WHITELIST:
            violations.append("Unauthorized invite link")
    
    return violations

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    
    # Skip auto-mod for moderators and administrators
    if message.author.guild_permissions.administrator or \
       message.author.guild_permissions.manage_messages or \
       message.author.guild_permissions.moderate_members or \
       message.author.guild_permissions.ban_members or \
       message.author.guild_permissions.kick_members:
        # Still give XP to mods/admins, just skip auto-mod
        user_id = str(message.author.id)
        if user_id not in user_levels:
            user_levels[user_id] = {"xp": 0, "level": 1, "messages": 0}
        
        user_levels[user_id]["xp"] += XP_PER_MESSAGE
        user_levels[user_id]["messages"] += 1
        
        current_level = user_levels[user_id]["level"]
        required_xp = current_level * XP_PER_LEVEL
        
        if user_levels[user_id]["xp"] >= required_xp:
            user_levels[user_id]["level"] += 1
            user_levels[user_id]["xp"] = 0
            
            embed = discord.Embed(
                title="🎉 Level Up!",
                description=f"{message.author.mention} reached level **{user_levels[user_id]['level']}**!",
                color=discord.Color.gold()
            )
            await message.channel.send(embed=embed, delete_after=10)
        
        save_data(LEVELS_FILE, user_levels)
        await bot.process_commands(message)
        return
    
    user_id = str(message.author.id)
    
    # Initialize user data
    if user_id not in user_levels:
        user_levels[user_id] = {"xp": 0, "level": 1, "messages": 0}
    
    # Anti-spam detection (rapid messages)
    current_time = datetime.now()
    if user_id not in user_message_times:
        user_message_times[user_id] = []
    
    user_message_times[user_id].append(current_time)
    user_message_times[user_id] = [
        t for t in user_message_times[user_id] 
        if (current_time - t).total_seconds() < SPAM_INTERVAL
    ]
    
    if automod_config.get("spam", True) and len(user_message_times[user_id]) > SPAM_THRESHOLD:
        try:
            await message.delete()
            warning_msg = await message.channel.send(
                f"⚠️ {message.author.mention} Stop spamming!",
                delete_after=5
            )
            user_message_times[user_id] = []
            
            # Log spam violation
            auto_mod_violations[user_id]["count"] += 1
            auto_mod_violations[user_id]["last_violation"] = current_time
            
            # Auto-timeout after 3 violations
            if auto_mod_violations[user_id]["count"] >= 3:
                try:
                    await message.author.timeout(timedelta(minutes=10), reason="Auto-mod: Multiple spam violations")
                    await message.channel.send(
                        f"🔨 {message.author.mention} has been timed out for 10 minutes due to repeated violations.",
                        delete_after=10
                    )
                    auto_mod_violations[user_id]["count"] = 0
                except:
                    pass
            
            return
        except:
            pass
    
    # Enhanced auto-moderation checks
    violations = await check_auto_moderation(message)
    
    if violations:
        try:
            await message.delete()
            
            violation_text = ", ".join(violations)
            await message.channel.send(
                f"⚠️ {message.author.mention} Message deleted: {violation_text}",
                delete_after=5
            )
            
            # Track violations
            auto_mod_violations[user_id]["count"] += 1
            auto_mod_violations[user_id]["last_violation"] = current_time
            
            # Log to mod-logs channel
            log_channel = discord.utils.get(message.guild.text_channels, name=LOG_CHANNEL_NAME)
            if log_channel:
                embed = discord.Embed(
                    title="🛡️ Auto-Moderation Action",
                    color=discord.Color.orange(),
                    timestamp=discord.utils.utcnow()
                )
                embed.add_field(name="User", value=f"{message.author.mention}", inline=True)
                embed.add_field(name="Channel", value=message.channel.mention, inline=True)
                embed.add_field(name="Violations", value=violation_text, inline=False)
                embed.add_field(name="Message Content", value=message.content[:1000], inline=False)
                embed.add_field(name="Total Violations", value=str(auto_mod_violations[user_id]["count"]), inline=True)
                await log_channel.send(embed=embed)
            
            # Auto-timeout after 3 violations
            if auto_mod_violations[user_id]["count"] >= 3:
                try:
                    await message.author.timeout(timedelta(minutes=10), reason=f"Auto-mod: Multiple violations ({violation_text})")
                    await message.channel.send(
                        f"🔨 {message.author.mention} has been timed out for 10 minutes due to repeated violations.",
                        delete_after=10
                    )
                    auto_mod_violations[user_id]["count"] = 0
                    
                    if log_channel:
                        embed = discord.Embed(
                            title="🔨 Auto-Timeout Applied",
                            description=f"{message.author.mention} timed out for 10 minutes",
                            color=discord.Color.red(),
                            timestamp=discord.utils.utcnow()
                        )
                        await log_channel.send(embed=embed)
                except:
                    pass
            
            return
        except:
            pass
    
    # Add XP (only if message wasn't deleted)
    user_levels[user_id]["xp"] += XP_PER_MESSAGE
    user_levels[user_id]["messages"] += 1
    
    # Check for level up
    current_level = user_levels[user_id]["level"]
    required_xp = current_level * XP_PER_LEVEL
    
    if user_levels[user_id]["xp"] >= required_xp:
        user_levels[user_id]["level"] += 1
        user_levels[user_id]["xp"] = 0
        
        embed = discord.Embed(
            title="🎉 Level Up!",
            description=f"{message.author.mention} reached level **{user_levels[user_id]['level']}**!",
            color=discord.Color.gold()
        )
        await message.channel.send(embed=embed, delete_after=10)
    
    save_data(LEVELS_FILE, user_levels)
    await bot.process_commands(message)

@bot.tree.command(name="rank", description="Check your or someone else's rank")
async def rank(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    user_id = str(member.id)
    
    if user_id not in user_levels:
        await interaction.response.send_message("This user has no rank yet!", ephemeral=True)
        return
    
    data = user_levels[user_id]
    embed = discord.Embed(
        title=f"📊 {member.display_name}'s Rank",
        color=discord.Color.blue()
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Level", value=data["level"], inline=True)
    embed.add_field(name="XP", value=f"{data['xp']}/{data['level'] * XP_PER_LEVEL}", inline=True)
    embed.add_field(name="Messages", value=data["messages"], inline=True)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="leaderboard", description="Show the top 10 members by level")
async def leaderboard(interaction: discord.Interaction):
    sorted_users = sorted(
        user_levels.items(),
        key=lambda x: (x[1]["level"], x[1]["xp"]),
        reverse=True
    )[:10]
    
    embed = discord.Embed(
        title="🏆 Leaderboard",
        description="Top 10 members by level",
        color=discord.Color.gold()
    )
    
    for idx, (user_id, data) in enumerate(sorted_users, 1):
        try:
            user = await bot.fetch_user(int(user_id))
            embed.add_field(
                name=f"{idx}. {user.name}",
                value=f"Level {data['level']} | {data['messages']} messages",
                inline=False
            )
        except:
            pass
    
    await interaction.response.send_message(embed=embed)

# ==================== MODERATION COMMANDS ====================

async def log_action(guild, action_type, moderator, target, reason):
    """Log moderation actions"""
    log_channel = discord.utils.get(guild.text_channels, name=LOG_CHANNEL_NAME)
    
    if log_channel:
        embed = discord.Embed(
            title=f"📋 {action_type}",
            color=discord.Color.blue(),
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="Moderator", value=f"{moderator.mention}", inline=True)
        embed.add_field(name="Target", value=f"{target.mention}", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        await log_channel.send(embed=embed)
    
    mod_logs.append({
        "type": action_type,
        "moderator": str(moderator),
        "target": str(target),
        "reason": reason,
        "timestamp": datetime.now().isoformat()
    })
    save_data(LOGS_FILE, mod_logs)

@bot.tree.command(name="ban", description="Ban a member from the server")
@app_commands.describe(member="The member to ban", reason="Reason for ban")
@app_commands.default_permissions(ban_members=True)
async def ban(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if member == interaction.user:
        await interaction.response.send_message("❌ You cannot ban yourself!", ephemeral=True)
        return
    
    if member.top_role >= interaction.user.top_role:
        await interaction.response.send_message("❌ You cannot ban someone with equal or higher role!", ephemeral=True)
        return
    
    try:
        await member.ban(reason=reason)
        embed = discord.Embed(
            title="Member Banned 🔨",
            color=discord.Color.red()
        )
        embed.add_field(name="User", value=f"{member.mention} ({member})", inline=True)
        embed.add_field(name="Moderator", value=f"{interaction.user}", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)
        await log_action(interaction.guild, "Ban", interaction.user, member, reason)
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="kick", description="Kick a member from the server")
@app_commands.describe(member="The member to kick", reason="Reason for kick")
@app_commands.default_permissions(kick_members=True)
async def kick(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if member == interaction.user:
        await interaction.response.send_message("❌ You cannot kick yourself!", ephemeral=True)
        return
    
    if member.top_role >= interaction.user.top_role:
        await interaction.response.send_message("❌ You cannot kick someone with equal or higher role!", ephemeral=True)
        return
    
    try:
        await member.kick(reason=reason)
        embed = discord.Embed(
            title="Member Kicked 👢",
            color=discord.Color.gold()
        )
        embed.add_field(name="User", value=f"{member.mention} ({member})", inline=True)
        embed.add_field(name="Moderator", value=f"{interaction.user}", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)
        await log_action(interaction.guild, "Kick", interaction.user, member, reason)
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="timeout", description="Timeout a member")
@app_commands.describe(member="The member to timeout", minutes="Duration in minutes", reason="Reason for timeout")
@app_commands.default_permissions(moderate_members=True)
async def timeout(interaction: discord.Interaction, member: discord.Member, minutes: int, reason: str = "No reason provided"):
    if member == interaction.user:
        await interaction.response.send_message("❌ You cannot timeout yourself!", ephemeral=True)
        return
    
    if member.top_role >= interaction.user.top_role:
        await interaction.response.send_message("❌ You cannot timeout someone with equal or higher role!", ephemeral=True)
        return
    
    if minutes < 1 or minutes > 40320:
        await interaction.response.send_message("❌ Duration must be between 1 minute and 28 days (40320 minutes)!", ephemeral=True)
        return
    
    try:
        duration = timedelta(minutes=minutes)
        await member.timeout(duration, reason=reason)
        embed = discord.Embed(
            title="Member Timed Out ⏱️",
            color=discord.Color.orange()
        )
        embed.add_field(name="User", value=f"{member.mention} ({member})", inline=True)
        embed.add_field(name="Duration", value=f"{minutes} minutes", inline=True)
        embed.add_field(name="Moderator", value=f"{interaction.user}", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)
        await log_action(interaction.guild, "Timeout", interaction.user, member, f"{minutes}min - {reason}")
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="untimeout", description="Remove timeout from a member")
@app_commands.describe(member="The member to remove timeout from")
@app_commands.default_permissions(moderate_members=True)
async def untimeout(interaction: discord.Interaction, member: discord.Member):
    try:
        await member.timeout(None)
        await interaction.response.send_message(f"✅ Removed timeout from {member.mention}")
        await log_action(interaction.guild, "Timeout Removed", interaction.user, member, "Timeout removed")
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="purge", description="Delete multiple messages")
@app_commands.describe(amount="Number of messages to delete (1-100)")
@app_commands.default_permissions(manage_messages=True)
async def purge(interaction: discord.Interaction, amount: int):
    if amount < 1 or amount > 100:
        await interaction.response.send_message("❌ Please provide a number between 1 and 100.", ephemeral=True)
        return
    
    try:
        await interaction.response.defer(ephemeral=True)
        await interaction.channel.purge(limit=amount)
        await interaction.followup.send(f"✅ Deleted {amount} messages.", ephemeral=True)
        await log_action(interaction.guild, "Purge", interaction.user, interaction.channel, f"Deleted {amount} messages")
    except Exception as e:
        await interaction.followup.send(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="warn", description="Warn a member")
@app_commands.describe(member="The member to warn", reason="Reason for warning")
@app_commands.default_permissions(moderate_members=True)
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    user_id = str(member.id)
    
    if user_id not in warned_users:
        warned_users[user_id] = []
    
    warned_users[user_id].append({
        "reason": reason,
        "moderator": str(interaction.user),
        "timestamp": datetime.now().isoformat()
    })
    save_data(WARNINGS_FILE, warned_users)
    
    try:
        embed = discord.Embed(
            title="Member Warned ⚠️",
            color=discord.Color.yellow()
        )
        embed.add_field(name="User", value=f"{member.mention} ({member})", inline=True)
        embed.add_field(name="Warnings", value=str(len(warned_users[user_id])), inline=True)
        embed.add_field(name="Moderator", value=f"{interaction.user}", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)
        
        try:
            dm_embed = discord.Embed(
                title=f"Warning from {interaction.guild.name}",
                description=f"You have been warned by {interaction.user}",
                color=discord.Color.yellow()
            )
            dm_embed.add_field(name="Reason", value=reason)
            dm_embed.add_field(name="Total Warnings", value=str(len(warned_users[user_id])))
            await member.send(embed=dm_embed)
        except:
            pass
        
        await log_action(interaction.guild, "Warning", interaction.user, member, reason)
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="warnings", description="Check warnings for a member")
@app_commands.describe(member="The member to check warnings for (leave empty for yourself)")
async def warnings(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    user_id = str(member.id)
    
    if user_id not in warned_users or not warned_users[user_id]:
        await interaction.response.send_message(f"{member.mention} has no warnings!", ephemeral=True)
        return
    
    embed = discord.Embed(
        title=f"⚠️ Warnings for {member.display_name}",
        color=discord.Color.yellow()
    )
    
    for idx, warning in enumerate(warned_users[user_id], 1):
        embed.add_field(
            name=f"Warning #{idx}",
            value=f"**Reason:** {warning['reason']}\n**By:** {warning['moderator']}\n**Date:** {warning['timestamp'][:10]}",
            inline=False
        )
    
    await interaction.response.send_message(embed=embed)

# ==================== JOIN ROLE SYSTEM ====================

@bot.tree.command(name="setjoinrole", description="Set a role that new members automatically get")
@app_commands.describe(role="The role to give to new members")
@app_commands.default_permissions(manage_roles=True)
async def set_join_role(interaction: discord.Interaction, role: discord.Role):
    """Set auto-role for new members"""
    guild_id = str(interaction.guild.id)
    
    if guild_id not in join_roles:
        join_roles[guild_id] = []
    
    if role.id in join_roles[guild_id]:
        await interaction.response.send_message(f"❌ {role.mention} is already a join role!", ephemeral=True)
        return
    
    join_roles[guild_id].append(role.id)
    save_data(JOIN_ROLES_FILE, join_roles)
    
    await interaction.response.send_message(f"✅ New members will automatically receive {role.mention}")

@bot.tree.command(name="removejoinrole", description="Remove a role from auto-assign on join")
@app_commands.describe(role="The role to remove from auto-assign")
@app_commands.default_permissions(manage_roles=True)
async def remove_join_role(interaction: discord.Interaction, role: discord.Role):
    """Remove auto-role for new members"""
    guild_id = str(interaction.guild.id)
    
    if guild_id not in join_roles or role.id not in join_roles[guild_id]:
        await interaction.response.send_message(f"❌ {role.mention} is not a join role!", ephemeral=True)
        return
    
    join_roles[guild_id].remove(role.id)
    save_data(JOIN_ROLES_FILE, join_roles)
    
    await interaction.response.send_message(f"✅ Removed {role.mention} from join roles")

@bot.tree.command(name="listjoinroles", description="List all auto-assigned join roles")
async def list_join_roles(interaction: discord.Interaction):
    """List all join roles"""
    guild_id = str(interaction.guild.id)
    
    if guild_id not in join_roles or not join_roles[guild_id]:
        await interaction.response.send_message("❌ No join roles configured!", ephemeral=True)
        return
    
    roles = []
    for role_id in join_roles[guild_id]:
        role = interaction.guild.get_role(role_id)
        if role:
            roles.append(role.mention)
    
    embed = discord.Embed(
        title="👋 Join Roles",
        description="New members automatically receive these roles:\n" + "\n".join(roles),
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed)

# ==================== REACTION ROLE SYSTEM ====================

@bot.tree.command(name="reactionrole", description="Create a reaction role message")
@app_commands.describe(
    title="Title of the reaction role message",
    description="Description of the reaction role message"
)
@app_commands.default_permissions(manage_roles=True)
async def create_reaction_role(interaction: discord.Interaction, title: str, description: str):
    """Create a reaction role message"""
    embed = discord.Embed(
        title=title,
        description=description + "\n\n**React below to get roles!**",
        color=discord.Color.blue()
    )
    embed.set_footer(text="React to get your role | Remove reaction to lose role")
    
    await interaction.response.send_message("✅ Creating reaction role message...", ephemeral=True)
    message = await interaction.channel.send(embed=embed)
    
    # Store message ID
    reaction_roles[str(message.id)] = {}
    save_data(REACTION_ROLES_FILE, reaction_roles)
    
    await interaction.followup.send(
        f"✅ Reaction role message created! Message ID: `{message.id}`\n"
        f"Use `/addreactionrole {message.id} <emoji> <role>` to add roles.",
        ephemeral=True
    )

@bot.tree.command(name="addreactionrole", description="Add a role to a reaction role message")
@app_commands.describe(
    message_id="The ID of the reaction role message",
    emoji="The emoji to react with",
    role="The role to give"
)
@app_commands.default_permissions(manage_roles=True)
async def add_reaction_role(interaction: discord.Interaction, message_id: str, emoji: str, role: discord.Role):
    """Add a reaction role to a message"""
    if message_id not in reaction_roles:
        await interaction.response.send_message("❌ Invalid message ID! Create a reaction role message first.", ephemeral=True)
        return
    
    try:
        # Get the message
        message = await interaction.channel.fetch_message(int(message_id))
        
        # Add reaction to message
        await message.add_reaction(emoji)
        
        # Store reaction role mapping
        reaction_roles[message_id][emoji] = role.id
        save_data(REACTION_ROLES_FILE, reaction_roles)
        
        await interaction.response.send_message(
            f"✅ Added reaction role: {emoji} → {role.mention}",
            ephemeral=True
        )
    except discord.NotFound:
        await interaction.response.send_message("❌ Message not found in this channel!", ephemeral=True)
    except discord.HTTPException:
        await interaction.response.send_message("❌ Invalid emoji!", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="removereactionrole", description="Remove a role from a reaction role message")
@app_commands.describe(
    message_id="The ID of the reaction role message",
    emoji="The emoji to remove"
)
@app_commands.default_permissions(manage_roles=True)
async def remove_reaction_role(interaction: discord.Interaction, message_id: str, emoji: str):
    """Remove a reaction role from a message"""
    if message_id not in reaction_roles or emoji not in reaction_roles[message_id]:
        await interaction.response.send_message("❌ Reaction role not found!", ephemeral=True)
        return
    
    try:
        # Get the message and remove reaction
        message = await interaction.channel.fetch_message(int(message_id))
        await message.clear_reaction(emoji)
        
        # Remove from storage
        del reaction_roles[message_id][emoji]
        save_data(REACTION_ROLES_FILE, reaction_roles)
        
        await interaction.response.send_message(f"✅ Removed reaction role: {emoji}", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="listreactionroles", description="List all reaction roles for a message")
@app_commands.describe(message_id="The ID of the reaction role message")
async def list_reaction_roles(interaction: discord.Interaction, message_id: str):
    """List all reaction roles on a message"""
    if message_id not in reaction_roles or not reaction_roles[message_id]:
        await interaction.response.send_message("❌ No reaction roles found for this message!", ephemeral=True)
        return
    
    embed = discord.Embed(
        title="🎭 Reaction Roles",
        description=f"Reaction roles for message `{message_id}`:",
        color=discord.Color.blue()
    )
    
    for emoji, role_id in reaction_roles[message_id].items():
        role = interaction.guild.get_role(role_id)
        if role:
            embed.add_field(name=emoji, value=role.mention, inline=True)
    
    await interaction.response.send_message(embed=embed)

@bot.event
async def on_raw_reaction_add(payload):
    """Handle reaction role assignment"""
    # Ignore bot reactions
    if payload.user_id == bot.user.id:
        return
    
    message_id = str(payload.message_id)
    
    # Check if this message has reaction roles
    if message_id not in reaction_roles:
        return
    
    emoji = str(payload.emoji)
    
    # Check if this emoji is mapped to a role
    if emoji not in reaction_roles[message_id]:
        return
    
    # Get the guild and member
    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return
    
    member = guild.get_member(payload.user_id)
    if not member:
        return
    
    # Get the role
    role_id = reaction_roles[message_id][emoji]
    role = guild.get_role(role_id)
    
    if not role:
        return
    
    # Add the role
    try:
        await member.add_roles(role, reason="Reaction role")
        print(f"✅ Gave {role.name} to {member.name}")
    except Exception as e:
        print(f"❌ Error giving role: {e}")

@bot.event
async def on_raw_reaction_remove(payload):
    """Handle reaction role removal"""
    message_id = str(payload.message_id)
    
    # Check if this message has reaction roles
    if message_id not in reaction_roles:
        return
    
    emoji = str(payload.emoji)
    
    # Check if this emoji is mapped to a role
    if emoji not in reaction_roles[message_id]:
        return
    
    # Get the guild and member
    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return
    
    member = guild.get_member(payload.user_id)
    if not member:
        return
    
    # Get the role
    role_id = reaction_roles[message_id][emoji]
    role = guild.get_role(role_id)
    
    if not role:
        return
    
    # Remove the role
    try:
        await member.remove_roles(role, reason="Reaction role removed")
        print(f"✅ Removed {role.name} from {member.name}")
    except Exception as e:
        print(f"❌ Error removing role: {e}")

# ==================== AUTO-MOD CONFIGURATION COMMANDS ====================

@bot.tree.command(name="automod", description="Configure auto-moderation settings")
@app_commands.describe(
    feature="Feature to toggle",
    enabled="Enable (True) or disable (False)"
)
@app_commands.choices(feature=[
    app_commands.Choice(name="Message Spam", value="spam"),
    app_commands.Choice(name="Excessive Caps", value="caps"),
    app_commands.Choice(name="Mention Spam", value="mentions"),
    app_commands.Choice(name="Suspicious Links", value="links"),
    app_commands.Choice(name="Emoji Spam", value="emojis"),
    app_commands.Choice(name="Duplicate Messages", value="duplicates"),
    app_commands.Choice(name="Discord Invites", value="invites"),
    app_commands.Choice(name="Bad Words", value="badwords")
])
@app_commands.default_permissions(administrator=True)
async def automod_config_cmd(interaction: discord.Interaction, feature: app_commands.Choice[str], enabled: bool):
    """Toggle auto-mod features"""
    features_desc = {
        "spam": "Message spam detection",
        "caps": "Excessive caps detection",
        "mentions": "Mention spam detection",
        "links": "Suspicious link detection",
        "emojis": "Emoji spam detection",
        "duplicates": "Duplicate message detection",
        "invites": "Discord invite link detection",
        "badwords": "Bad word filter"
    }
    
    # Update config and save it
    automod_config[feature.value] = enabled
    save_data(AUTOMOD_CONFIG_FILE, automod_config)
    
    status = "✅ Enabled" if enabled else "❌ Disabled"
    await interaction.response.send_message(
        f"{status} auto-moderation for: **{features_desc[feature.value]}**"
    )

@bot.tree.command(name="violations", description="Check auto-mod violations for a user")
@app_commands.describe(member="The member to check violations for")
@app_commands.default_permissions(moderate_members=True)
async def check_violations(interaction: discord.Interaction, member: discord.Member = None):
    """Check auto-mod violation count"""
    member = member or interaction.user
    user_id = str(member.id)
    
    if user_id not in auto_mod_violations or auto_mod_violations[user_id]["count"] == 0:
        await interaction.response.send_message(
            f"✅ {member.mention} has no auto-mod violations!",
            ephemeral=True
        )
        return
    
    violations = auto_mod_violations[user_id]
    last_violation = violations["last_violation"]
    time_diff = datetime.now() - last_violation if last_violation else None
    
    embed = discord.Embed(
        title=f"🛡️ Auto-Mod Violations for {member.display_name}",
        color=discord.Color.orange()
    )
    embed.add_field(name="Total Violations", value=str(violations["count"]), inline=True)
    if time_diff:
        embed.add_field(name="Last Violation", value=f"{time_diff.seconds // 60} minutes ago", inline=True)
    embed.set_thumbnail(url=member.display_avatar.url)
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="clearviolations", description="Clear auto-mod violations for a user")
@app_commands.describe(member="The member to clear violations for")
@app_commands.default_permissions(administrator=True)
async def clear_violations(interaction: discord.Interaction, member: discord.Member):
    """Clear auto-mod violation count"""
    user_id = str(member.id)
    
    if user_id in auto_mod_violations:
        auto_mod_violations[user_id] = {"count": 0, "last_violation": None}
    
    await interaction.response.send_message(
        f"✅ Cleared auto-mod violations for {member.mention}"
    )

@bot.tree.command(name="addrole", description="Give a role to a member")
@app_commands.describe(member="The member to give the role to", role="The role to give")
@app_commands.default_permissions(manage_roles=True)
async def addrole(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    try:
        await member.add_roles(role)
        await interaction.response.send_message(f"✅ Added {role.mention} to {member.mention}")
        await log_action(interaction.guild, "Role Added", interaction.user, member, f"Added role: {role.name}")
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

@bot.tree.command(name="removerole", description="Remove a role from a member")
@app_commands.describe(member="The member to remove the role from", role="The role to remove")
@app_commands.default_permissions(manage_roles=True)
async def removerole(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    try:
        await member.remove_roles(role)
        await interaction.response.send_message(f"✅ Removed {role.mention} from {member.mention}")
        await log_action(interaction.guild, "Role Removed", interaction.user, member, f"Removed role: {role.name}")
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)

# ==================== LOGGING ====================

@bot.tree.command(name="logs", description="View recent moderation logs")
@app_commands.describe(limit="Number of logs to show (default: 10)")
@app_commands.default_permissions(view_audit_log=True)
async def logs(interaction: discord.Interaction, limit: int = 10):
    if not mod_logs:
        await interaction.response.send_message("No logs found!", ephemeral=True)
        return
    
    embed = discord.Embed(
        title="📋 Recent Moderation Logs",
        color=discord.Color.blue()
    )
    
    for log in mod_logs[-limit:]:
        embed.add_field(
            name=f"{log['type']} - {log['timestamp'][:10]}",
            value=f"Mod: {log['moderator']}\nTarget: {log['target']}\nReason: {log['reason']}",
            inline=False
        )
    
    await interaction.response.send_message(embed=embed)

# ==================== WELCOME SYSTEM ====================

@bot.event
async def on_member_join(member):
    # Auto-assign join roles
    guild_id = str(member.guild.id)
    if guild_id in join_roles:
        for role_id in join_roles[guild_id]:
            role = member.guild.get_role(role_id)
            if role:
                try:
                    await member.add_roles(role, reason="Auto-assign join role")
                    print(f"✅ Gave {role.name} to {member.name}")
                except Exception as e:
                    print(f"❌ Error giving join role: {e}")
    
    # Send welcome message
    channel = None
    
    for ch in member.guild.text_channels:
        if "welcome" in ch.name.lower():
            channel = ch
            break
    
    if not channel:
        channel = member.guild.system_channel
    
    if not channel:
        for ch in member.guild.text_channels:
            if ch.permissions_for(member.guild.me).send_messages:
                channel = ch
                break
    
    if not channel:
        return
    
    embed = discord.Embed(
        title="Welcome to the Server! 👋",
        description=f"Hey {member.mention}, welcome to **{member.guild.name}**!",
        color=discord.Color.blue()
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Member Count", value=f"You're member #{member.guild.member_count}", inline=True)
    embed.add_field(name="Account Created", value=f"<t:{int(member.created_at.timestamp())}:R>", inline=True)
    embed.set_footer(text="Make sure to read the rules!")
    embed.timestamp = discord.utils.utcnow()
    
    await channel.send(embed=embed)

# ==================== HELP COMMAND ====================

@bot.tree.command(name="help", description="Show all available commands")
async def help_command(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🤖 Bot Commands",
        description="Here are all available slash commands:",
        color=discord.Color.blue()
    )
    
    embed.add_field(
        name="🎵 Music Player",
        value="`/join` - Join voice channel\n`/leave` - Leave voice\n`/play <query>` - Play song\n`/pause` - Pause song\n`/resume` - Resume song\n`/skip` - Skip song\n`/queue` - Show queue\n`/nowplaying` - Current song\n`/volume <0-100>` - Set volume\n`/clear` - Clear queue",
        inline=False
    )
    
    embed.add_field(
        name="🛡️ Auto-Moderation",
        value="`/automod` - Configure auto-mod\n`/violations` - Check violations\n`/clearviolations` - Clear violations",
        inline=False
    )
    
    embed.add_field(
        name="🔨 Moderation",
        value="`/ban` - Ban a member\n`/kick` - Kick a member\n`/timeout` - Timeout a member\n`/untimeout` - Remove timeout\n`/warn` - Warn a member\n`/warnings` - Check warnings\n`/purge` - Delete messages",
        inline=False
    )
    
    embed.add_field(
        name="📊 Leveling",
        value="`/rank` - Check rank/level\n`/leaderboard` - View top members",
        inline=False
    )
    
    embed.add_field(
        name="👥 Roles",
        value="`/addrole` - Give a role\n`/removerole` - Remove a role",
        inline=False
    )
    
    embed.add_field(
        name="🎭 Reaction Roles",
        value="`/reactionrole` - Create reaction role message\n`/addreactionrole` - Add reaction role\n`/removereactionrole` - Remove reaction role\n`/listreactionroles` - List reaction roles",
        inline=False
    )
    
    embed.add_field(
        name="👋 Join Roles",
        value="`/setjoinrole` - Set auto-role for new members\n`/removejoinrole` - Remove auto-role\n`/listjoinroles` - List join roles",
        inline=False
    )
    
    embed.add_field(
        name="📋 Logging",
        value="`/logs` - View mod logs",
        inline=False
    )
    
    embed.set_footer(text="All data is saved automatically! | Use / to see all commands")
    embed.timestamp = discord.utils.utcnow()
    await interaction.response.send_message(embed=embed)

# ==================== BOT EVENTS ====================

@bot.event
async def on_ready():
    try:
        # Sync commands
        synced = await bot.tree.sync()
        print(f"✅ Bot is online as {bot.user}")
        print(f"✅ Synced {len(synced)} slash commands")
        print(f"💾 Data Storage: Active (bot_data/)")
        print(f"📊 Leveling System: Active")
        print(f"🛡️ Auto-Moderation: Active")
        print(f"📋 Logging System: Active")
        print(f"🎭 Reaction Roles: Active")
        print(f"👋 Join Roles: Active")
        
        if MUSIC_ENABLED:
            print(f"🎵 Music Player: Active")
        else:
            print(f"⚠️  Music Player: Disabled (install yt-dlp and FFmpeg)")
        
        print(f"\n⚠️  IMPORTANT: Use slash commands with / (forward slash)")
        print(f"    Example: /help, /automod, /ban")
        print(f"    NOT: !help, !automod, !ban\n")
        await bot.change_presence(activity=discord.Activity(
            type=discord.ActivityType.watching, 
            name="/help for commands"
        ))
    except Exception as e:
        print(f"❌ Error syncing commands: {e}")
        print(f"   Try: Remove bot from server and re-invite with applications.commands scope")

# Run the bot
if __name__ == "__main__":
    bot.run(TOKEN)