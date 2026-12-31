import type { Ctx, MilkdownPlugin } from "@milkdown/kit/ctx";
import type { NodeType } from "@milkdown/kit/prose/model";
import { joinTextblockForward } from "@milkdown/kit/prose/commands";
import { liftListItem, wrapInList } from "@milkdown/kit/prose/schema-list";
import { EditorState, TextSelection, type Command, type Transaction } from "@milkdown/kit/prose/state";
import {
  bulletListKeymap,
  bulletListSchema,
  headingKeymap,
  listItemKeymap,
  listItemSchema,
  orderedListKeymap,
  orderedListSchema,
} from "@milkdown/kit/preset/commonmark";
import { $command, $useKeymap } from "@milkdown/kit/utils";

/**
 * How lists behave under the toolbar and the keyboard (RADD-1587), where Milkdown's own bindings
 * differ from what people expect of a list: its list commands only ever wrap, and it binds Delete
 * to the same "join to the left" as Backspace.
 */

interface ListTypes {
  bullet: NodeType;
  ordered: NodeType;
  item: NodeType;
}

const listTypes = (ctx: Ctx): ListTypes => ({
  bullet: bulletListSchema.type(ctx),
  ordered: orderedListSchema.type(ctx),
  item: listItemSchema.type(ctx),
});

/** The innermost list around each text block between `from` and `to`; null for one outside a list. */
function listsAround(tr: Transaction, { bullet, ordered }: ListTypes) {
  const found: { block: number; list: number | null }[] = [];
  const { from, to } = tr.selection;
  tr.doc.nodesBetween(from, to, (node, pos) => {
    if (!node.isTextblock) return true;
    const $pos = tr.doc.resolve(pos);
    let list: number | null = null;
    for (let depth = $pos.depth; depth > 0 && list === null; depth--) {
      const type = $pos.node(depth).type;
      if (type === bullet || type === ordered) list = $pos.before(depth);
    }
    found.push({ block: pos, list });
    return false;
  });
  return found;
}

/** Lift every selected block out of every list around it, as ONE undoable change. */
function unwrapLists(tr: Transaction, types: ListTypes): boolean {
  for (;;) {
    const listed = listsAround(tr, types).find((entry) => entry.list !== null);
    if (!listed) return tr.docChanged;
    // `liftListItem` reads a state and dispatches a transaction; run it on a bare one and copy its steps.
    const selection = TextSelection.create(tr.doc, listed.block + 1);
    const lifted = liftListItem(types.item)(EditorState.create({ doc: tr.doc, selection }), (step) =>
      step.steps.forEach((each) => tr.step(each)),
    );
    if (!lifted) return tr.docChanged;
  }
}

/** Turn a list into the other kind, items and all: numbering lives on the items too. */
function convertList(tr: Transaction, position: number, target: NodeType, types: ListTypes) {
  const list = tr.doc.nodeAt(position);
  if (!list) return;
  tr.setNodeMarkup(position, target, { spread: list.attrs.spread });
  const ordered = target === types.ordered;
  list.forEach((item, offset, index) => {
    tr.setNodeMarkup(position + 1 + offset, undefined, {
      ...item.attrs,
      listType: ordered ? "ordered" : "bullet",
      label: ordered ? `${index + 1}.` : "•",
    });
  });
}

/** The list buttons: text becomes a list, that list becomes text again, the other kind converts. */
function toggleList(ctx: Ctx, kind: "bullet" | "ordered"): Command {
  return (state, dispatch) => {
    const types = listTypes(ctx);
    const target = types[kind];
    const tr = state.tr;
    const lists = listsAround(tr, types).map((entry) => entry.list);
    if (lists.length === 0 || lists.includes(null)) return wrapInList(target)(state, dispatch);
    const others = new Set(lists.filter((pos): pos is number => pos !== null && tr.doc.nodeAt(pos)?.type !== target));
    if (others.size === 0) {
      if (!unwrapLists(tr, types)) return false;
    } else {
      others.forEach((position) => convertList(tr, position, target, types));
    }
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

export const toggleBulletListCommand = $command("RaddToggleBulletList", (ctx) => () => toggleList(ctx, "bullet"));
export const toggleOrderedListCommand = $command("RaddToggleOrderedList", (ctx) => () => toggleList(ctx, "ordered"));

/** Backspace before an item's first character takes the item out of its list, one level at a time;
 *  the text, if any, stays on its own line. */
const backspaceOutOfList = (ctx: Ctx): Command => (state, dispatch) => {
  const item = listItemSchema.type(ctx);
  const { selection } = state;
  if (!(selection instanceof TextSelection) || !selection.$cursor) return false;
  const { $cursor } = selection;
  const atItemStart = $cursor.parentOffset === 0 && $cursor.depth > 1
    && $cursor.node(-1).type === item && $cursor.index(-1) === 0;
  return atItemStart && liftListItem(item)(state, dispatch);
};

/** Delete after an item's last character pulls the next item's text up onto the line. */
const deleteIntoNextItem = (ctx: Ctx): Command => (state, dispatch, view) => {
  const { $from } = state.selection;
  const inItem = $from.depth > 1 && $from.node(-1).type === listItemSchema.type(ctx);
  return inItem && joinTextblockForward(state, dispatch, view);
};

/** Ahead of the presets' bindings (50) and the base keymap. */
const PRIORITY = 60;

const raddListKeymap = $useKeymap("raddListKeymap", {
  BackspaceOutOfList: { shortcuts: "Backspace", priority: PRIORITY, command: backspaceOutOfList },
  DeleteIntoNextItem: { shortcuts: "Delete", priority: PRIORITY, command: deleteIntoNextItem },
  ToggleBulletList: { shortcuts: "Mod-Alt-8", priority: PRIORITY, command: (ctx) => toggleList(ctx, "bullet") },
  ToggleOrderedList: { shortcuts: "Mod-Alt-7", priority: PRIORITY, command: (ctx) => toggleList(ctx, "ordered") },
});

/** Take back the preset bindings the ones above replace, and Delete from the two that treat it as
 *  Backspace: at the start of a list item or a heading it must delete the character to its right. */
export const releasePresetListKeys = (ctx: Ctx) => {
  ctx.update(listItemKeymap.key, (keys) => ({ ...keys, LiftFirstListItem: { shortcuts: [] } }));
  ctx.update(headingKeymap.key, (keys) => ({ ...keys, DowngradeHeading: { shortcuts: "Backspace" } }));
  ctx.update(bulletListKeymap.key, (keys) => ({ ...keys, WrapInBulletList: { shortcuts: [] } }));
  ctx.update(orderedListKeymap.key, (keys) => ({ ...keys, WrapInOrderedList: { shortcuts: [] } }));
};

export const listEditing: MilkdownPlugin[] = [
  toggleBulletListCommand,
  toggleOrderedListCommand,
  ...raddListKeymap,
];
