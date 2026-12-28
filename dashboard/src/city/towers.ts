// Downtown: the ten things Oni works with. Plain data, so that the flat plan needs none of the 3D code.
export interface Tower { key: string; label: string; groups: string[]; x: number; z: number; /** where its name goes first: see labels.ts */ first: number; top: number; /** how far from its middle the roof is that Oni's marker stands on */ mark?: number; r: number }

/** Around a square, low in front and high behind, so that none stands in another's way. */
export const TOWERS: Tower[] = [
  { key: "codex", label: "Codex", groups: ["codex"], x: -50, z: -13, first: 0, top: 46, r: 10 },
  { key: "google", label: "Gmail & Google", groups: ["google"], x: -26, z: -36, first: 0, top: 58, mark: -7.4, r: 11 },
  { key: "web", label: "The web", groups: ["researcher"], x: 1, z: -40, first: 0, top: 54, r: 9 },
  { key: "mac", label: "Mac apps", groups: ["mac"], x: 28, z: -36, first: 0, top: 48, r: 10 },
  { key: "calendar", label: "Calendar", groups: ["schedule", "task"], x: -51, z: 17, first: 0, top: 33, r: 10 },
  { key: "runpod", label: "RunPod", groups: ["runpod", "runpod_volume"], x: 50, z: -13, first: 0, top: 36, r: 9 },
  { key: "files", label: "Files & shell", groups: ["builtin", "own_code"], x: -30, z: 40, first: 5, top: 27, r: 9 },
  { key: "voice", label: "Voice & sound", groups: ["elevenlabs"], x: 0, z: 45, first: 0, top: 25, r: 9 },
  { key: "screens", label: "Screens", groups: ["stage", "phone"], x: 51, z: 17, first: 0, top: 24, r: 9 },
  { key: "desk", label: "Oni's desk", groups: ["vault", "skill", "conversation", "board", "misc"], x: 30, z: 40, first: 5, top: 27, r: 9 },
];
