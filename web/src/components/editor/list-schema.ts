import type { MilkdownPlugin } from "@milkdown/kit/ctx";
import type { Node } from "@milkdown/kit/prose/model";
import { bulletListSchema, orderedListSchema } from "@milkdown/kit/preset/commonmark";
import { extendListItemSchemaForTask } from "@milkdown/kit/preset/gfm";

/**
 * Lists whose `spread` was stored as TEXT still load (RADD-1590).
 *
 * Milkdown before 7.22 parsed a list's `spread` into "true"/"false", and ProseMirror from 1.25.12
 * refuses to build a node whose attribute has the wrong type. An editor binding may hold a document
 * whose attributes are kept as they were first written, and may drop a node it cannot build for
 * everyone who shares that document: opening it would lose every list. A tab still running the
 * older bundle goes on writing the text form. So text is accepted here, and read back as the
 * boolean it stands for when saving.
 */
const STORED_SPREAD = "boolean|string";

const withBooleanSpread = (node: Node): Node =>
  typeof node.attrs.spread === "string"
    ? node.type.create({ ...node.attrs, spread: node.attrs.spread === "true" }, node.content, node.marks)
    : node;

type ListSchema = typeof bulletListSchema | typeof orderedListSchema | typeof extendListItemSchemaForTask;

function acceptStoredSpread(schema: ListSchema): MilkdownPlugin[] {
  return [...schema.extendSchema((previous) => (ctx) => {
    const base = previous(ctx);
    return {
      ...base,
      attrs: { ...base.attrs, spread: { ...base.attrs?.spread, validate: STORED_SPREAD } },
      toMarkdown: {
        ...base.toMarkdown,
        runner: (state, node) => base.toMarkdown.runner(state, withBooleanSpread(node)),
      },
    };
  })];
}

/** Registered after the presets: a schema with the same id replaces the earlier one. */
export const storedListSchemas = [bulletListSchema, orderedListSchema, extendListItemSchemaForTask]
  .flatMap(acceptStoredSpread);
