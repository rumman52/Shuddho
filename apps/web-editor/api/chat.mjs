import { checkBotId } from "botid/server";
import { createChatHandler } from "../server/temporary-chat.mjs";

const chat = createChatHandler({
  getKey: () => process.env.DEEPSEEK_API_KEY,
  verify: async () => {
    const result = await checkBotId({
      developmentOptions: { isDevelopment: false },
      advancedOptions: { checkLevel: "basic" },
    });
    return result.isBot === false && !result.isVerifiedBot;
  },
  send: (url, options) => fetch(url, options),
  observe: event => console.info(JSON.stringify(event)),
});

export async function POST(request) {
  return chat(request);
}
