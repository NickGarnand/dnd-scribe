import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { CampaignDirectory } from "../src/campaigns.js";
import { loadConfig } from "../src/config.js";
import { ConsentStore } from "../src/consent.js";

const G1 = "100000000000000001";
const G2 = "100000000000000002";

describe("CampaignDirectory", () => {
  const dir = mkdtempSync(join(tmpdir(), "camp-"));
  writeFileSync(join(dir, "cos.yaml"), `name: Curse of Strahd\ndiscord:\n  guild_id: "${G1}"\n  voice_channel_id: "200000000000000001"\nexcluded: ["300000000000000001"]\n`);
  writeFileSync(join(dir, "lmop.yaml"), `name: Lost Mine\ndiscord:\n  guild_id: "${G1}"\n`);
  writeFileSync(join(dir, "other.yaml"), `name: Other\ndiscord:\n  guild_id: ${G2}\n`);
  writeFileSync(join(dir, "_example.yaml"), "name: Template\n");
  writeFileSync(join(dir, "broken.yaml"), "name: [oops");
  const campaigns = new CampaignDirectory(dir);

  it("skips templates and broken files", () => {
    expect(campaigns.list().map((c) => c.slug)).toEqual(["cos", "lmop", "other"]);
  });
  it("keeps long ids as strings", () => {
    expect(campaigns.get("cos")!.excluded).toEqual(["300000000000000001"]);
  });
  it("picks a default by voice channel, or the only campaign on a server", () => {
    expect(campaigns.pickDefault(G1, "200000000000000001")?.slug).toBe("cos");
    expect(campaigns.pickDefault(G1)).toBeUndefined(); // ambiguous
    expect(campaigns.pickDefault(G2)?.slug).toBe("other");
  });
});

describe("ConsentStore", () => {
  it("persists opt-in per server and fails closed on a corrupt file", () => {
    const path = join(mkdtempSync(join(tmpdir(), "consent-")), "consent.json");
    const store = new ConsentStore(path);
    store.set(G1, "u1", true);
    expect(new ConsentStore(path).hasConsented(G1, "u1")).toBe(true);
    expect(new ConsentStore(path).hasConsented(G2, "u1")).toBe(false);
    store.set(G1, "u1", false);
    expect(new ConsentStore(path).hasConsented(G1, "u1")).toBe(false);
    writeFileSync(path, "{not json");
    expect(new ConsentStore(path).hasConsented(G1, "u1")).toBe(false);
    expect(readFileSync(path, "utf8")).toBe("{not json");
  });
});

describe("loadConfig", () => {
  it("explains missing settings in plain English", () => {
    expect(() => loadConfig({})).toThrow(/DISCORD_TOKEN is missing[\s\S]*How to fix it/);
  });
  it("accepts a complete config", () => {
    const cfg = loadConfig({ DISCORD_TOKEN: "x".repeat(70), DISCORD_CLIENT_ID: "123456789012345678", DISCORD_DEV_GUILD_ID: "" });
    expect(cfg.RECORDER_PORT).toBe(8765);
    expect(cfg.DISCORD_DEV_GUILD_ID).toBeUndefined();
    expect(cfg.dataDir).toMatch(/data$/);
  });
});
