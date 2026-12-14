/**
 * Recorder entry point: connect to Discord, register /scribe, serve the local
 * control API, and shut down cleanly (saving any recording in progress).
 */
import { join } from "node:path";
import { generateDependencyReport } from "@discordjs/voice";
import { Client, Events, GatewayIntentBits } from "discord.js";
import { CampaignDirectory } from "./campaigns.js";
import { DiscordAnnouncer, registerInteractionHandlers, scribeCommand } from "./commands.js";
import { loadConfig } from "./config.js";
import { ConsentStore } from "./consent.js";
import { startControlApi } from "./controlApi.js";
import { logger } from "./logger.js";
import { RecordingManager } from "./manager.js";

async function main(): Promise<void> {
  let config;
  try {
    config = loadConfig();
  } catch (err) {
    logger.fatal((err as Error).message);
    process.exit(1);
  }
  logger.level = config.LOG_LEVEL;
  logger.debug("\n" + generateDependencyReport());

  const client = new Client({
    // Guilds: servers/channels. GuildVoiceStates: who is in which voice channel
    // (required for voice). No message-content intent: the bot never reads chat.
    intents: [GatewayIntentBits.Guilds, GatewayIntentBits.GuildVoiceStates],
  });

  const manager = new RecordingManager(
    client,
    config,
    new CampaignDirectory(config.campaignsDir),
    new ConsentStore(join(config.dataDir, "consent.json")),
  );
  manager.announcer = new DiscordAnnouncer(client);
  manager.recoverInterruptedSessions();
  registerInteractionHandlers(client, manager);

  client.on(Events.VoiceStateUpdate, (before, after) => {
    if (after.member && after.channelId && after.channelId !== before.channelId) {
      void manager.onMemberJoined(after.member, after.channelId);
    }
  });

  client.once(Events.ClientReady, async (ready) => {
    logger.info(`Logged in to Discord as ${ready.user.tag} (in ${ready.guilds.cache.size} servers)`);
    // Register /scribe automatically so DMs never have to run a separate step.
    // Guild commands show up instantly; global ones can take up to an hour the first time.
    try {
      const body = [scribeCommand.toJSON()];
      if (config.DISCORD_DEV_GUILD_ID) await ready.application.commands.set(body, config.DISCORD_DEV_GUILD_ID);
      else await ready.application.commands.set(body);
      logger.info("Slash commands registered");
    } catch (err) {
      logger.error({ err: String(err) }, "Could not register slash commands");
    }
    const invite = `https://discord.com/oauth2/authorize?client_id=${config.DISCORD_CLIENT_ID}&scope=bot%20applications.commands&permissions=1051648`;
    if (ready.guilds.cache.size === 0) logger.warn(`The bot isn't in any server yet. Invite it with: ${invite}`);
  });

  client.on(Events.Error, (err) => logger.error({ err }, "Discord client error"));

  const server = startControlApi(config, manager);

  let shuttingDown = false;
  const shutdown = async (signal: string) => {
    if (shuttingDown) return;
    shuttingDown = true;
    logger.info(`${signal} received: saving any recording in progress and shutting down`);
    await manager.stopAll();
    server.close();
    await client.destroy();
    process.exit(0);
  };
  process.on("SIGINT", () => void shutdown("SIGINT"));
  process.on("SIGTERM", () => void shutdown("SIGTERM"));
  process.on("unhandledRejection", (err) => logger.error({ err }, "Unhandled promise rejection"));

  try {
    await client.login(config.DISCORD_TOKEN);
  } catch (err) {
    const code = (err as { code?: string }).code;
    if (code === "TokenInvalid") {
      logger.fatal(
        "Discord rejected the bot token. How to fix it: in the Discord Developer Portal, open your app > Bot > " +
          "Reset Token, and paste the new token into .env as DISCORD_TOKEN.",
      );
    } else if (code === "DisallowedIntents") {
      logger.fatal("Discord refused the bot's permissions (intents). Re-check docs/discord-setup.md step 1.");
    } else {
      logger.fatal(
        `Couldn't reach Discord (${(err as Error).message}). How to fix it: check this PC's internet ` +
          "connection and firewall, then start the recorder again.",
      );
    }
    await manager.stopAll();
    process.exit(1);
  }
}

void main();
