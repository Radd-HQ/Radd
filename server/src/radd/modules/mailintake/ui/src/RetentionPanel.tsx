import { ScopedSettings } from "@radd/plugin-sdk";

/** RADD-1048: what the desk KEEPS, apart from what it sends — whether old copies of inbound mail
 *  are deleted, and after how long. */
export function RetentionPanel() {
  return (
    <section data-email-retention>
      <div className="mb-3">
        <h3 className="text-sm font-semibold text-heading">Email copies</h3>
        <p className="text-meta text-fg-muted">
          Radd keeps a copy of every email exactly as it arrived, in case part of a message is lost
          when it becomes an issue or a comment. Deleting a copy leaves the issue, its comments and
          its attachments as they are.
        </p>
      </div>
      <ScopedSettings
        scope="instance"
        section="email.retention"
        emptyLabel="No copies are kept — the email plugin is disabled."
      />
    </section>
  );
}
