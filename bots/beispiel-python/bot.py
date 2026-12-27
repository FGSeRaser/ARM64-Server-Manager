# Beispiel-Bot für den ARM64 Server Manager – von FGSeRaser (https://github.com/FGSeRaser)
# Zeigt die Regeln der Ordnerstruktur: Token aus config.env (Umgebungsvariable),
# dauerhafte Daten nur in DATA_DIR (= data/), das wird beim Backup gesichert.
import json, os
import discord
from discord import app_commands

TOKEN = os.environ["TOKEN"]
DATA = os.path.join(os.environ.get("DATA_DIR", "data"), "stats.json")


def load():
    try:
        with open(DATA, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"pings": 0}


def save(d):
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(d, f)


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await self.tree.sync()

    async def on_ready(self):
        await self.change_presence(activity=discord.Game(os.environ.get("STATUS_TEXT", "online")))
        print(f"Eingeloggt als {self.user} – auf {len(self.guilds)} Server(n)", flush=True)


bot = Bot()


@bot.tree.command(name="ping", description="Antwortet mit Pong und der Latenz")
async def ping(interaction: discord.Interaction):
    d = load()
    d["pings"] += 1
    save(d)
    await interaction.response.send_message(
        f"🏓 Pong! {round(bot.latency * 1000)} ms – schon {d['pings']}× gepingt.\n"
        f"Läuft mit dem ARM64 Server Manager · github.com/FGSeRaser")


bot.run(TOKEN)
