// Beispiel-Bot für den ARM64 Server Manager – von FGSeRaser (https://github.com/FGSeRaser)
const { Client, GatewayIntentBits, REST, Routes, SlashCommandBuilder } = require('discord.js');
const fs = require('fs');
const path = require('path');

const TOKEN = process.env.TOKEN;
const DATA = path.join(process.env.DATA_DIR || 'data', 'stats.json');
const load = () => { try { return JSON.parse(fs.readFileSync(DATA, 'utf8')); } catch { return { pings: 0 }; } };
const save = (d) => { fs.mkdirSync(path.dirname(DATA), { recursive: true }); fs.writeFileSync(DATA, JSON.stringify(d)); };

const client = new Client({ intents: [GatewayIntentBits.Guilds] });

client.once('ready', async () => {
  const cmd = new SlashCommandBuilder().setName('ping').setDescription('Antwortet mit Pong');
  await new REST().setToken(TOKEN).put(Routes.applicationCommands(client.user.id), { body: [cmd.toJSON()] });
  console.log(`Eingeloggt als ${client.user.tag} – auf ${client.guilds.cache.size} Server(n)`);
});

client.on('interactionCreate', async (i) => {
  if (!i.isChatInputCommand() || i.commandName !== 'ping') return;
  const d = load(); d.pings += 1; save(d);
  await i.reply(`🏓 Pong! ${client.ws.ping} ms – schon ${d.pings}× gepingt.\nLäuft mit dem ARM64 Server Manager · github.com/FGSeRaser`);
});

client.login(TOKEN);
