/**
 * The three sibling Tashkent Today / Bugun / Сегодня channels.
 * Lang-keyed channel ID + username + subscribe-strip — single source of truth.
 */

export type Lang = "ru" | "uz" | "en";

export interface Channel {
  lang: Lang;
  /** Bot API chat id of the channel itself. */
  chatId: string;
  /** Public username (no @). */
  username: string;
  /** Linked discussion-group chat id, where channel post comments land. */
  discussionChatId: string;
}

export const CHANNELS: Channel[] = [
  { lang: "ru", chatId: "-1003508120976", username: "TashkentSegodnia",  discussionChatId: "-1003963813440" },
  { lang: "uz", chatId: "-1003755289855", username: "ToshkentBugunNews", discussionChatId: "-1003729509961" },
  { lang: "en", chatId: "-1003933045881", username: "TashkentTodayNews", discussionChatId: "-1003965033903" },
];

/** Subscribe-strip footer per language. Each language puts its own channel first. */
export const SUBSCRIBE: Record<Lang, string> = {
  ru: "👉 [@TashkentSegodnia](https://t.me/TashkentSegodnia) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews)",
  uz: "👉 [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
  en: "👉 [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
};
