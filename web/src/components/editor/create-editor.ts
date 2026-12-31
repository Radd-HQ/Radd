import {
  Editor,
  defaultValueCtx,
  editorViewOptionsCtx,
  rootCtx,
} from "@milkdown/kit/core";
import { commonmark } from "@milkdown/kit/preset/commonmark";
import { gfm } from "@milkdown/kit/preset/gfm";
import { clipboard } from "@milkdown/kit/plugin/clipboard";
import { history } from "@milkdown/kit/plugin/history";
import { indent, indentConfig } from "@milkdown/kit/plugin/indent";
import { listener, listenerCtx } from "@milkdown/kit/plugin/listener";
import { trailing } from "@milkdown/kit/plugin/trailing";
import { upload } from "@milkdown/kit/plugin/upload";
import { listEditing, releasePresetListKeys } from "./list-commands";
import { storedListSchemas } from "./list-schema";

/**
 * The editor engine: Milkdown commonmark + gfm with listener, history, indent, trailing, clipboard,
 * upload. In ONE place because the editor and the read-only viewer must be the same engine, or "read
 * and edit look identical" holds only until someone adds a plugin to one of them.
 */
interface EditorOptions {
  root: HTMLElement;
  /** Initial markdown. The editor is uncontrolled after creation. */
  value: string;
  /** False for the viewer — same engine, no editing. A function is asked per
   *  transaction: a BOUND editor (RADD-1397) answers false until its binding
   *  has bound, so nothing typed into the local copy is silently replaced by
   *  the copy it is bound to. */
  editable: boolean | (() => boolean);
  /** Fires on every edit with the current markdown. Omitted for the viewer. */
  onMarkdown?: (markdown: string) => void;
  /** Off for a bound editor (RADD-1397): the binding's undo takes over, so
   *  Mod-z undoes YOUR edits to a shared copy, not a colleague's. Default on. */
  history?: boolean;
}

export function makeEditor({
  root,
  value,
  editable,
  onMarkdown,
  history: withHistory = true,
}: EditorOptions): Editor {
  const isEditable = typeof editable === "function" ? editable : () => editable;
  const editor = Editor.make()
    .config((ctx) => {
      ctx.set(rootCtx, root);
      ctx.set(defaultValueCtx, value);
      // A FUNCTION, not a boolean: ProseMirror asks per transaction, so a
      // viewer that later becomes editable needs no rebuild.
      ctx.set(editorViewOptionsCtx, { editable: isEditable });
      // Four spaces, matching what the editor used to indent with — a change
      // here would rewrite the leading whitespace of every nested list on save.
      ctx.update(indentConfig.key, (base) => ({ ...base, size: 4 }));
    })
    .config((ctx) => {
      if (onMarkdown) ctx.get(listenerCtx).markdownUpdated((_ctx, markdown) => onMarkdown(markdown));
    })
    .config(releasePresetListKeys)
    .use(commonmark)
    .use(gfm)
    .use(storedListSchemas)
    .use(listEditing)
    .use(listener);
  if (withHistory) editor.use(history);
  return (
    editor
      .use(indent)
      .use(trailing)
      .use(clipboard)
      // Registered unconditionally so the paste/drop path exists; the surfaces
      // that can upload supply the uploader through `uploadConfig`, and the ones
      // that cannot leave it at the default, which drops the file.
      .use(upload)
  );
}
