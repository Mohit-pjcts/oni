import { Monitor, Moon, Sun } from "lucide-react";
import { IconButton } from "@/components/ui/Button";
import { useTheme, type Theme } from "@/lib/theme";

const NEXT: Record<Theme, Theme> = { system: "light", light: "dark", dark: "system" };
export const THEMES = { system: { icon: Monitor, label: "Match the Mac" }, light: { icon: Sun, label: "Light" }, dark: { icon: Moon, label: "Dark" } } as const;

export function ThemeButton() {
  const { theme, setTheme } = useTheme();
  const { icon: Icon, label } = THEMES[theme], next = THEMES[NEXT[theme]].label;
  return <IconButton label={`Theme: ${label}. Change to ${next}`} onClick={() => setTheme(NEXT[theme])}><Icon aria-hidden /></IconButton>;
}
