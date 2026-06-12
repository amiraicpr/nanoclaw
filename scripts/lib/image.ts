import { appendCost, callerName, GEMINI_FLASH_IMAGE_COST_USD } from "./cost-log.ts";

/**
 * Unified Gemini image generator with the Tashkent channels' house style.
 *
 * Every rubric image goes through here — guarantees a consistent visual
 * brand: warm orange-pink + deep teal + cream, vintage Soviet-modernist
 * tourism poster meets modern editorial illustration, SECULAR (no
 * mosques/minarets/religious symbols), no text in image.
 *
 * Per-rubric variation comes through `theme` (short Russian phrase) and
 * `moodKind` (drives the emotional register).
 */

export const GEMINI_FLASH = "google/gemini-2.5-flash-image";

export type ImageMood = "celebratory" | "memorial" | "professional" | "observance" | "history" | "neutral";

const MOOD_TEXT: Record<ImageMood, string> = {
  celebratory:  "celebratory, festive, warm — flowers, lights, gathering vibes",
  memorial:     "respectful, contemplative — soft light, dignified, somber",
  professional: "warm, appreciative — people at meaningful work",
  observance:   "calm, cultural — gentle scene",
  history:      "documentary, period-appropriate — historical setting",
  neutral:      "calm, welcoming, postcard-ready",
};

const STYLE_BASE = `Style: vintage Soviet-modernist tourism poster meets modern editorial illustration. Warm orange-pink and deep teal palette, cream highlights, flat geometric shapes, gentle film-grain texture. SECULAR — no mosques, no minarets, no religious symbols. Tashkent setting (cityscape, parks, streets, or seasonal landscape as the theme calls for).

Wide composition. No text in the image. No watermarks. No copyrighted likenesses.`;

interface GenerateOpts {
  /** Short Russian phrase describing what the scene should depict. */
  theme: string;
  /** Drives the emotional register. Default "neutral". */
  mood?: ImageMood;
  /** Optional override of additional style hints (appended after STYLE_BASE). */
  extra?: string;
  /** OpenRouter API key. */
  key: string;
  /** Override model. Default GEMINI_FLASH. */
  model?: string;
}

/** Generate a single illustration. Returns PNG bytes or null on failure. */
export async function generateImage(opts: GenerateOpts): Promise<Buffer | null> {
  const safeTheme = opts.theme.replace(/[\n"\\]/g, " ").slice(0, 200);
  const moodLine = `Mood: ${MOOD_TEXT[opts.mood ?? "neutral"]}.`;
  const prompt = `Stylized illustration for a daily Tashkent channel post.

Theme: ${safeTheme}

${STYLE_BASE}

${moodLine}${opts.extra ? `\n\n${opts.extra}` : ""}`;

  try {
    const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: { Authorization: `Bearer ${opts.key}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        model: opts.model ?? GEMINI_FLASH,
        modalities: ["text", "image"],
        messages: [{ role: "user", content: prompt }],
      }),
    });
    if (!res.ok) {
      console.error(`Image gen HTTP ${res.status} ${res.statusText}`);
      return null;
    }
    const body = await res.json();
    const dataUrl = body.choices?.[0]?.message?.images?.[0]?.image_url?.url;
    if (typeof dataUrl !== "string") {
      console.error("Image gen: no image_url in response");
      return null;
    }
    // Log cost — fixed per-image approximation.
    try {
      appendCost({
        ts: new Date().toISOString(),
        caller: callerName(),
        provider: "gemini",
        model: opts.model ?? GEMINI_FLASH,
        cost_usd: GEMINI_FLASH_IMAGE_COST_USD,
      });
    } catch { /* ignore */ }
    return Buffer.from(dataUrl.replace(/^data:image\/[^;]*;base64,/, ""), "base64");
  } catch (err) {
    console.error(`Image gen error: ${err instanceof Error ? err.message : err}`);
    return null;
  }
}
