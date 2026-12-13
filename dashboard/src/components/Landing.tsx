import { Composer, type VoiceControls } from "./Composer";
import { OniGreetingCloud } from "./chat/OniGreetingCloud";

/** The home screen: the wallpaper (rendered by App behind this), Oni's greeting, and the box. */
export function Landing({ onSend, voice, notice }: { onSend: (text: string) => void; voice: VoiceControls; notice: string | null }) {
  return (
    <div className="relative z-10 flex h-full flex-col items-center px-4 pb-6 pt-8">
      <OniGreetingCloud name="Mohit" />
      <div className="min-h-8 flex-1" />
      <div className="flex w-full max-w-[720px] flex-col gap-2">
        {notice && <div className="rounded-xl border border-alarm/50 bg-alarm/15 px-3 py-1.5 text-xs text-white/85">{notice}</div>}
        <Composer onSend={onSend} onStop={() => {}} running={false} voice={voice} placeholder="Ask Oni anything, or press the mic to talk" />
      </div>
    </div>
  );
}
