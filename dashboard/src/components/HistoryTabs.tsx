import type { OniApi } from "../api";
import type { useChat } from "../useChat";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { Chat } from "./Chat";
import { History } from "./History";

const LABEL = "panel-label text-[0.7rem]";

/** History: the live detailed Chat (tool calls, results, approvals) on the left of Conversation (what Oni did on each turn). */
export function HistoryTabs({ api, chat }: { api: OniApi; chat: ReturnType<typeof useChat> }) {
  return (
    <Tabs defaultValue="chat" className="h-full min-h-0 gap-3 p-4">
      <TabsList variant="line">
        <TabsTrigger value="chat" className={LABEL}>Chat</TabsTrigger>
        <TabsTrigger value="conversation" className={LABEL}>Conversation</TabsTrigger>
      </TabsList>
      <TabsContent value="chat" keepMounted className="legacy flex min-h-0 flex-col"><Chat chat={chat} /></TabsContent>
      <TabsContent value="conversation" keepMounted className="flex min-h-0 flex-col overflow-auto"><div className="legacy"><History api={api} /></div></TabsContent>
    </Tabs>
  );
}
