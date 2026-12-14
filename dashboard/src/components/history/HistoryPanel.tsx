import { ConversationTab } from "./ConversationTab";
import { RenderBoundary } from "./RenderBoundary";

// The full-fidelity counterpart to the chat panel (STEPS 158). ChatPanel shows only the dialogue; this shows
// everything the system did in the conversation: every tool call with its arguments and output, every
// delegation and what the specialist did and said inside it.
//
// Stage calls live here too, in the conversation where they were made (STEPS 36): a Backstage or iPhone call
// expands to its Stage run (every task, step and helper call), and an Onstage call expands to the question,
// the steps it said and how many shapes it drew. There are no separate Stage or Onstage lists: a run nobody
// asked Oni for (the hotkey, Stage's own panel) belongs to no conversation, so it is not shown here.
//
// App.tsx remounts this component (`key={activeThreadId}`) whenever the thread switches.
export function HistoryPanel({ threadId }: { threadId?: string }) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <RenderBoundary what="the conversation">
        <ConversationTab threadId={threadId} />
      </RenderBoundary>
    </div>
  );
}
