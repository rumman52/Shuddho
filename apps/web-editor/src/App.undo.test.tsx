import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import App from "./App";
import { SuggestionCard } from "./components/SuggestionCard";
import { editorSnapshot, recordEditorEdit, travelEditorHistory, type EditorHistory } from "./lib/editorHistory";
import type { Suggestion } from "@shared/schemas/contracts";

const originalText = "আমি  বাংলা লিখি ।";
const correctedText = "আমি বাংলা লিখি।";
const suggestions: Suggestion[] = [
  { id: "spacing", rule_id: "spacing", category: "spacing", subtype: "test", span_start: 3, span_end: 5,
    original_text: "  ", replacement_options: [" "], confidence: 1, explanation_bn: "ফাঁকা", explanation_en: "Spacing", source: "rule", severity: "low" },
  { id: "punctuation", rule_id: "punctuation", category: "punctuation", subtype: "test", span_start: 15, span_end: 17,
    original_text: " ।", replacement_options: ["।"], confidence: 1, explanation_bn: "যতিচিহ্ন", explanation_en: "Punctuation", source: "rule", severity: "low" },
];

async function withEditor(run: (fixture: any) => Promise<void>) {
  const originals = { window: globalThis.window, fetch: globalThis.fetch, frame: globalThis.requestAnimationFrame };
  const stored = new Map<string, string>();
  let timerId = 0;
  const timers = new Map<number, () => void>();
  const nativeListeners = new Map<string, EventListener>();
  const textarea = { selectionStart: 3, selectionEnd: 5, focus() {},
    setSelectionRange(start: number, end: number) { this.selectionStart = start; this.selectionEnd = end; },
    addEventListener(type: string, listener: EventListener) { nativeListeners.set(type, listener); },
    removeEventListener(type: string) { nativeListeners.delete(type); },
  };
  globalThis.window = {
    localStorage: { getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => stored.set(key, value), removeItem: (key: string) => stored.delete(key) },
    location: { hostname: "localhost", origin: "http://localhost:5173" },
    setTimeout: (callback: () => void) => { timers.set(++timerId, callback); return timerId; },
    clearTimeout: (id: number) => timers.delete(id),
  } as unknown as Window & typeof globalThis;
  globalThis.requestAnimationFrame = (callback) => { callback(0); return 1; };
  const requests: { text: string; includeLLM: boolean }[] = [];
  let deferNextCheck = false;
  let releaseCheck: (() => void) | null = null;
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    let response: object = { ok: true, corrector_loaded: true, detector_loaded: true, preferences: {} };
    if (path.endsWith("/api/check")) {
      const request = JSON.parse(String(init?.body));
      requests.push({ text: request.text, includeLLM: request.options?.includeLLM === true });
      response = { normalizedText: request.text, suggestions: request.text === originalText ? suggestions : [],
        llm_requested: request.options?.includeLLM === true, llm_attempted: false, llm_status: "disabled", llm_provider: "disabled" };
      if (deferNextCheck) {
        deferNextCheck = false;
        // Deliberately ignore AbortSignal to model an already completed reply
        // arriving after an edit and undo have revisited the same text.
        await new Promise<void>(resolve => { releaseCheck = resolve; });
      }
    } else if (path.endsWith("/api/rewrite")) {
      response = { original_text: originalText, selection_start: null, selection_end: null, intent: "clarity",
        options: [{ id: "rewrite", label: "Test rewrite", rewritten_text: correctedText, explanation_en: "Test rewrite" }], warnings: [] };
    }
    return new Response(JSON.stringify(response), { status: 200, headers: { "content-type": "application/json" } });
  };
  let tree!: ReactTestRenderer;
  const changes: string[] = [];
  const onTextChange = (value: string) => changes.push(value);
  const editor = () => tree.root.findByProps({ "aria-label": "Bangla editor" });
  const button = (label: string) => tree.root.findAllByType("button").find(node => node.children.join("") === label)!;
  async function click(label: string) { await act(async () => button(label).props.onClick()); }
  async function key(key: string, modifiers: Record<string, unknown> = {}) {
    let prevented = false;
    await act(async () => editor().props.onKeyDown({ key, ctrlKey: true, metaKey: false, altKey: false, shiftKey: false,
      nativeEvent: { isComposing: false }, preventDefault() { prevented = true; }, ...modifiers }));
    return prevented;
  }
  async function type(value: string) {
    await act(async () => {
      nativeListeners.get("beforeinput")?.({ inputType: "insertText" } as unknown as Event);
      textarea.selectionStart = textarea.selectionEnd = value.length;
      editor().props.onChange({ target: { value, ...textarea }, currentTarget: { value, ...textarea } });
    });
  }
  try {
    await act(async () => { tree = create(<App initialText={originalText} onTextChange={onTextChange} />, {
      createNodeMock: element => element.type === "textarea" ? textarea : null,
    }); });
    await run({ tree, textarea, editor, button, click, key, type, requests, changes,
      async nativeHistory(inputType: string) {
        const event = new Event("beforeinput", { cancelable: true });
        Object.defineProperty(event, "inputType", { value: inputType });
        await act(async () => nativeListeners.get("beforeinput")?.(event));
        return event.defaultPrevented;
      },
      deferReview() { deferNextCheck = true; },
      async releaseReview() { await act(async () => { releaseCheck?.(); }); },
      async replaceDocument(text: string) { await act(async () => tree.update(<App initialText={text} onTextChange={onTextChange} />)); },
    });
  } finally {
    if (tree) await act(async () => tree.unmount());
    globalThis.window = originals.window;
    globalThis.fetch = originals.fetch;
    globalThis.requestAnimationFrame = originals.frame;
  }
}

test("bulk Bangla corrections undo as one edit, including after an AI-disabled review", async () => {
  await withEditor(async f => {
    await f.click("Deep AI Review");
    await f.click("Apply safe suggestions");
    assert.equal(f.editor().props.value, correctedText);
    await f.click("Deep AI Review");
    assert.equal(await f.key("z"), true);
    assert.equal(f.editor().props.value, originalText);
    assert.equal(f.changes.at(-1), originalText);
    assert.equal(f.textarea.selectionStart, 3);
    assert.equal(f.textarea.selectionEnd, 5);
    assert.equal(await f.key("z", { ctrlKey: false, metaKey: true, shiftKey: true }), true);
    assert.equal(f.editor().props.value, correctedText);
    await f.click("Undo");
    assert.equal(f.editor().props.value, originalText);
    await f.click("Redo");
    assert.equal(f.editor().props.value, correctedText);
  });
});

test("single suggestions and rewrites are undoable without losing Bangla text", async () => {
  await withEditor(async f => {
    await f.click("Deep AI Review");
    const card = f.tree.root.findAllByType(SuggestionCard)[0];
    await act(async () => card.props.onApply(card.props.suggestion, " "));
    assert.equal(f.editor().props.value, "আমি বাংলা লিখি ।");
    await f.key("z");
    assert.equal(f.editor().props.value, originalText);
    await f.click("Deep AI Review");
    await act(async () => f.tree.root.findAllByType(SuggestionCard)[0].props.onRewrite("clarity"));
    await f.click("Apply rewrite");
    assert.equal(f.editor().props.value, correctedText);
    await f.click("Undo");
    assert.equal(f.editor().props.value, originalText);
  });
});

test("undo invalidates an old analysis response even when text becomes identical again", async () => {
  await withEditor(async f => {
    await f.click("Deep AI Review");
    f.deferReview();
    await f.click("Deep AI Review");
    await f.click("Apply safe suggestions");
    await f.key("z");
    assert.equal(f.editor().props.value, originalText);
    await f.releaseReview();
    assert.equal(f.tree.root.findAllByType(SuggestionCard).length, 0);
    assert.equal(f.button("Deep AI Review").props.disabled, false);
  });
});

test("history is bounded and no-op input preserves redo", () => {
  let history: EditorHistory = { past: [], future: [] };
  for (let index = 0; index < 150; index += 1) {
    history = recordEditorEdit(history, editorSnapshot(String(index)), editorSnapshot(String(index + 1)));
  }
  assert.equal(history.past.length, 100);
  assert.equal(history.past[0].text, "50");
  const undone = travelEditorHistory(history, "undo", editorSnapshot("150"))!;
  assert.equal(undone.snapshot.text, "149");
  assert.equal(recordEditorEdit(undone.history, undone.snapshot, undone.snapshot), undone.history);
  assert.equal(travelEditorHistory(undone.history, "redo", undone.snapshot)?.snapshot.text, "150");
  for (let index = 0; index < 5; index += 1) {
    history = recordEditorEdit(history, editorSnapshot("x".repeat(600_000) + index), editorSnapshot(String(index)));
  }
  assert.ok(history.past.reduce((total, snapshot) => total + snapshot.text.length, 0) <= 2_000_000);
  assert.deepEqual(editorSnapshot("বাংলা", -2, 500), { text: "বাংলা", start: 0, end: 5 });
});

test("undo preserves later typing and a fresh edit clears redo", async () => {
  await withEditor(async f => {
    await f.click("Deep AI Review"); await f.click("Apply safe suggestions");
    await f.type(correctedText + " More text.");
    await f.key("z");
    assert.equal(f.editor().props.value, correctedText);
    await f.key("z");
    assert.equal(f.editor().props.value, originalText);
    await f.key("y");
    assert.equal(f.editor().props.value, correctedText);
    await f.type("Another draft");
    assert.equal(f.button("Redo").props.disabled, true);
    await f.key("y");
    assert.equal(f.editor().props.value, "Another draft");
  });
});

test("native history input uses the same bounded undo and redo stack", async () => {
  await withEditor(async f => {
    await f.click("Deep AI Review"); await f.click("Apply safe suggestions");
    assert.equal(await f.nativeHistory("historyUndo"), true);
    assert.equal(f.editor().props.value, originalText);
    assert.equal(await f.nativeHistory("historyRedo"), true);
    assert.equal(f.editor().props.value, correctedText);
  });
});

test("loading a different document clears correction history", async () => {
  await withEditor(async f => {
    await f.click("Deep AI Review"); await f.click("Apply safe suggestions");
    await f.replaceDocument("Different document");
    assert.equal(f.button("Undo").props.disabled, true);
    assert.equal(f.button("Redo").props.disabled, true);
    await f.key("z");
    assert.equal(f.editor().props.value, "Different document");
  });
});

test("undo restores the pre-edit caret when beforeinput is absent", async () => {
  await withEditor(async f => {
    await f.replaceDocument("abcde");
    f.textarea.selectionStart = f.textarea.selectionEnd = 3;
    await act(async () => f.editor().props.onSelect());
    // Browser changed the DOM before delivering onChange, without beforeinput.
    f.textarea.selectionStart = f.textarea.selectionEnd = 2;
    await act(async () => f.editor().props.onChange({ target: { value: "abde", ...f.textarea } }));
    await f.key("z");
    assert.equal(f.editor().props.value, "abcde");
    assert.equal(f.textarea.selectionStart, 3);
    assert.equal(f.textarea.selectionEnd, 3);
    await f.key("y");
    assert.equal(f.editor().props.value, "abde");
    assert.equal(f.textarea.selectionStart, 2);
  });
});

test("no-op suggestions do not create history and IME input is one undo operation", async () => {
  await withEditor(async f => {
    await f.click("Apply safe suggestions");
    assert.equal(f.button("Undo").props.disabled, true);
    await act(async () => f.editor().props.onCompositionStart({ currentTarget: f.textarea }));
    await f.type(originalText + " ব");
    assert.equal(await f.key("z", { nativeEvent: { isComposing: true } }), false);
    assert.equal(f.editor().props.value, originalText + " ব");
    await f.type(originalText + " বাংলা");
    await act(async () => f.editor().props.onCompositionEnd({ currentTarget: { ...f.textarea, value: originalText + " বাংলা" } }));
    await f.key("z");
    assert.equal(f.editor().props.value, originalText);
    assert.equal(f.button("Undo").props.disabled, true);
  });
});
