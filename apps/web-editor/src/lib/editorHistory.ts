export type EditorSnapshot = {
  text: string;
  start: number;
  end: number;
};

export type EditorHistory = {
  past: EditorSnapshot[];
  future: EditorSnapshot[];
};

const MAX_HISTORY_EDITS = 100;
const MAX_HISTORY_CHARACTERS = 2_000_000;

export function editorSnapshot(text: string, start = text.length, end = start): EditorSnapshot {
  const clamp = (value: number) => Math.max(0, Math.min(text.length, Number.isFinite(value) ? Math.trunc(value) : text.length));
  const first = clamp(start);
  return { text, start: first, end: Math.max(first, clamp(end)) };
}

function appendSnapshot(entries: EditorSnapshot[], snapshot: EditorSnapshot): EditorSnapshot[] {
  const result = [...entries, snapshot].slice(-MAX_HISTORY_EDITS);
  let characters = result.reduce((total, entry) => total + entry.text.length, 0);
  while (characters > MAX_HISTORY_CHARACTERS && result.length) {
    characters -= result.shift()!.text.length;
  }
  return result;
}

export function recordEditorEdit(history: EditorHistory, before: EditorSnapshot, after: EditorSnapshot): EditorHistory {
  if (before.text === after.text) return history;
  return { past: appendSnapshot(history.past, before), future: [] };
}

export function travelEditorHistory(history: EditorHistory, direction: "undo" | "redo", current: EditorSnapshot) {
  const source = direction === "undo" ? history.past : history.future;
  const snapshot = source.at(-1);
  if (!snapshot) return null;
  return {
    snapshot,
    history: direction === "undo"
      ? { past: source.slice(0, -1), future: appendSnapshot(history.future, current) }
      : { past: appendSnapshot(history.past, current), future: source.slice(0, -1) },
  };
}
