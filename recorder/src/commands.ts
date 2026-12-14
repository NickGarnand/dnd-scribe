/**
 * Slash commands (/scribe ...), opt-in buttons, and the chat announcements.
 */
import {
  ActionRowBuilder,
  ButtonBuilder,
  ButtonStyle,
  ChannelType,
  MessageFlags,
  PermissionFlagsBits,
  SlashCommandBuilder,
  type AutocompleteInteraction,
  type ButtonInteraction,
  type ChatInputCommandInteraction,
  type Client,
  type GuildMember,
  type Interaction,
  type SendableChannels,
} from "discord.js";
import { logger } from "./logger.js";
import { UserFacingError, type Announcer, type RecordingManager } from "./manager.js";
import type { RecordingSession, SessionInfo, SkipReason } from "./session.js";

const OPT_IN_ID = "scribe:optin";
const OPT_OUT_ID = "scribe:optout";

export const scribeCommand = new SlashCommandBuilder()
  .setName("scribe")
  .setDescription("Record and summarize your D&D session")
  .setDMPermission(false)
  .addSubcommand((s) =>
    s
      .setName("start")
      .setDescription("Start recording the voice channel")
      .addStringOption((o) =>
        o.setName("campaign").setDescription("Which campaign (optional if this server has one)").setAutocomplete(true),
      )
      .addChannelOption((o) =>
        o
          .setName("channel")
          .setDescription("Voice channel to record (default: the one you're in)")
          .addChannelTypes(ChannelType.GuildVoice, ChannelType.GuildStageVoice),
      ),
  )
  .addSubcommand((s) => s.setName("stop").setDescription("Stop recording and start the transcript + recap"))
  .addSubcommand((s) => s.setName("status").setDescription("Show what's being recorded"))
  .addSubcommand((s) => s.setName("optin").setDescription("Allow the bot to record your voice on this server"))
  .addSubcommand((s) =>
    s.setName("optout").setDescription("Stop recording your voice (also deletes your audio from a session in progress)"),
  );

const consentButtons = () =>
  new ActionRowBuilder<ButtonBuilder>().addComponents(
    new ButtonBuilder().setCustomId(OPT_IN_ID).setLabel("Record me").setStyle(ButtonStyle.Success).setEmoji("🎙️"),
    new ButtonBuilder().setCustomId(OPT_OUT_ID).setLabel("Don't record me").setStyle(ButtonStyle.Secondary),
  );

const REASON_TEXT: Record<SkipReason, string> = {
  not_opted_in: "hasn't opted in",
  excluded: "excluded by the DM",
  bot: "bot",
  opted_out: "opted out",
};

function mention(id: string): string {
  return `<@${id}>`;
}

function formatDuration(ms: number): string {
  const totalMin = Math.round(ms / 60_000);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return h ? `${h}h ${m}m` : `${m}m`;
}

/** Who may start/stop: server managers, the campaign's DM, or whoever started it. */
function canControl(member: GuildMember, manager: RecordingManager, campaignDmId?: string, starterId?: string): boolean {
  return (
    member.permissions.has(PermissionFlagsBits.ManageGuild) ||
    member.id === campaignDmId ||
    member.id === starterId ||
    // If no campaign has a DM set yet, allow anyone so first-time setup isn't blocked.
    manager.campaigns.forGuild(member.guild.id).every((c) => !c.dm.discord_id)
  );
}

export function statusText(session: RecordingSession): string {
  const s = session.summary();
  const recording = s.recording.length ? s.recording.map((p) => mention(p.id)).join(", ") : "nobody yet";
  const lines = [
    `🔴 Recording **${s.campaignName}** in 🔊 ${s.voiceChannel} for ${formatDuration(s.elapsedMs)}.`,
    `**Recording:** ${recording}`,
  ];
  if (s.notRecording.length) {
    lines.push(`**Not recorded:** ${s.notRecording.map((p) => `${mention(p.id)} (${REASON_TEXT[p.reason]})`).join(", ")}`);
  }
  return lines.join("\n");
}

/** Sends the privacy announcements to the right text channel. */
export class DiscordAnnouncer implements Announcer {
  constructor(private readonly client: Client) {}

  private async channelFor(session: RecordingSession): Promise<SendableChannels | undefined> {
    const id = session.info.text_channel_id;
    if (id) {
      const ch = await this.client.channels.fetch(id).catch(() => null);
      if (ch?.isSendable()) return ch;
    }
    // Fall back to the voice channel's built-in text chat.
    return session.voiceChannel.isSendable() ? session.voiceChannel : undefined;
  }

  async started(session: RecordingSession): Promise<void> {
    const channel = await this.channelFor(session);
    if (!channel) return;
    await channel.send({
      content:
        `${statusText(session)}\n\n` +
        "Only people who opted in are recorded, each on their own track. Click **Record me** to join in, " +
        "or **Don't record me** at any time (that also deletes your audio from this session).",
      components: [consentButtons()],
      allowedMentions: { parse: [] }, // list people without pinging them
    });
  }

  async stopped(session: RecordingSession, info: SessionInfo): Promise<void> {
    const channel = await this.channelFor(session);
    if (!channel) return;
    const ms = Date.parse(info.ended_at ?? new Date().toISOString()) - Date.parse(info.started_at);
    const people = Object.keys(info.participants).length;
    await channel.send({
      content:
        `⏹️ **Recording stopped**${info.interrupted ? " (the connection was lost, so I saved what I had)" : ""}. ` +
        `${formatDuration(ms)} recorded for ${people} ${people === 1 ? "person" : "people"}. ` +
        "The transcript and recap will appear in the Scribe app when they're ready.",
      allowedMentions: { parse: [] },
    });
  }

  async joinedWithoutConsent(session: RecordingSession, member: GuildMember): Promise<void> {
    const channel = await this.channelFor(session);
    if (!channel) return;
    await channel.send({
      content: `👋 ${mention(member.id)}, this session is being recorded. You're **not** being recorded unless you click **Record me**.`,
      components: [consentButtons()],
      allowedMentions: { users: [member.id] },
    });
  }
}

export function registerInteractionHandlers(client: Client, manager: RecordingManager): void {
  client.on("interactionCreate", async (interaction: Interaction) => {
    try {
      if (interaction.isAutocomplete()) return await handleAutocomplete(interaction, manager);
      if (interaction.isButton()) return await handleButton(interaction, manager);
      if (interaction.isChatInputCommand() && interaction.commandName === "scribe") {
        return await handleCommand(interaction, manager);
      }
    } catch (err) {
      const message =
        err instanceof UserFacingError ? err.message : "Something went wrong on my side. The details are in the recorder log.";
      if (!(err instanceof UserFacingError)) logger.error({ err }, "Interaction failed");
      if (interaction.isRepliable()) {
        const reply = { content: `⚠️ ${message}`, flags: MessageFlags.Ephemeral } as const;
        await (interaction.deferred || interaction.replied ? interaction.followUp(reply) : interaction.reply(reply)).catch(
          () => undefined,
        );
      }
    }
  });
}

async function handleAutocomplete(interaction: AutocompleteInteraction, manager: RecordingManager): Promise<void> {
  const typed = interaction.options.getFocused().toLowerCase();
  const choices = manager.campaigns
    .forGuild(interaction.guildId ?? "")
    .filter((c) => c.name.toLowerCase().includes(typed) || c.slug.includes(typed))
    .slice(0, 25)
    .map((c) => ({ name: c.name.slice(0, 100), value: c.slug }));
  await interaction.respond(choices);
}

async function handleButton(interaction: ButtonInteraction, manager: RecordingManager): Promise<void> {
  if (!interaction.inGuild()) return;
  if (interaction.customId === OPT_IN_ID) {
    await manager.setConsent(interaction.guildId, interaction.user.id, true);
    await interaction.reply({
      content: "✅ You're opted in. I'll record your voice on this server from now on. Use `/scribe optout` to stop anytime.",
      flags: MessageFlags.Ephemeral,
    });
  } else if (interaction.customId === OPT_OUT_ID) {
    await interaction.deferReply({ flags: MessageFlags.Ephemeral });
    await manager.setConsent(interaction.guildId, interaction.user.id, false);
    await interaction.editReply("🛑 You're opted out. I won't record you, and your audio from any session in progress was deleted.");
  }
}

async function handleCommand(interaction: ChatInputCommandInteraction, manager: RecordingManager): Promise<void> {
  if (!interaction.inCachedGuild()) {
    await interaction.reply({ content: "Use this command in a server.", flags: MessageFlags.Ephemeral });
    return;
  }
  const sub = interaction.options.getSubcommand();
  const { guild, member } = interaction;

  switch (sub) {
    case "start": {
      const slug = interaction.options.getString("campaign") ?? undefined;
      const channel = interaction.options.getChannel("channel", false, [ChannelType.GuildVoice, ChannelType.GuildStageVoice]);
      const campaign = manager.resolveCampaign(guild.id, slug, channel?.id ?? member.voice.channelId ?? undefined);
      if (!canControl(member, manager, campaign.dm.discord_id)) {
        throw new UserFacingError("Only the DM (or someone with Manage Server) can start a recording.");
      }
      // Joining voice can take a few seconds; Discord needs an answer within 3.
      await interaction.deferReply({ flags: MessageFlags.Ephemeral });
      const session = await manager.start({
        guild,
        campaignSlug: campaign.slug,
        voiceChannel: channel ?? undefined,
        startedBy: member,
        textChannelId: campaign.discord.text_channel_id ?? interaction.channelId,
      });
      await interaction.editReply(`Recording started. Session id: \`${session.id}\`. Use \`/scribe stop\` when you're done.`);
      return;
    }
    case "stop": {
      const session = manager.active(guild.id);
      if (!session) throw new UserFacingError("I'm not recording on this server right now.");
      if (!canControl(member, manager, session.campaign.dm.discord_id, session.info.started_by)) {
        throw new UserFacingError("Only the DM (or someone with Manage Server) can stop the recording.");
      }
      await interaction.deferReply({ flags: MessageFlags.Ephemeral });
      const info = await manager.stop(guild.id);
      await interaction.editReply(`Saved session \`${info.id}\`. Processing starts automatically.`);
      return;
    }
    case "status": {
      const session = manager.active(guild.id);
      await interaction.reply({
        content: session ? statusText(session) : "Not recording. Start with `/scribe start`.",
        flags: MessageFlags.Ephemeral,
        allowedMentions: { parse: [] },
      });
      return;
    }
    case "optin":
      await manager.setConsent(guild.id, member.id, true);
      await interaction.reply({ content: "✅ You're opted in to recording on this server.", flags: MessageFlags.Ephemeral });
      return;
    case "optout":
      await interaction.deferReply({ flags: MessageFlags.Ephemeral });
      await manager.setConsent(guild.id, member.id, false);
      await interaction.editReply("🛑 You're opted out. I won't record you, and your audio from any session in progress was deleted.");
      return;
  }
}
