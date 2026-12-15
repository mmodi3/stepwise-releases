import { useState } from "react";

/** A note: a button until it is pressed, then a box to write in, with its own send. */
export function Note(props: {
  open: string;
  send: string;
  busy: boolean;
  id?: string;
  hint?: string;
  quiet?: boolean;
  primary?: boolean;
  onSend: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  if (!open)
    return (
      <button
        id={props.id}
        className={`large ${props.quiet ? "quiet" : props.primary ? "primary wide-default" : ""}`}
        onClick={() => setOpen(true)}
      >
        {props.open}
      </button>
    );
  return (
    <form
      className="wide notebox"
      onSubmit={(event) => {
        event.preventDefault();
        if (!text.trim()) return;
        props.onSend(text);
        setText("");
        setOpen(false);
      }}
    >
      <textarea
        aria-label={props.open}
        placeholder={props.hint ?? "What should be different?"}
        autoFocus
        rows={3}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape") setOpen(false);
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey))
            event.currentTarget.form?.requestSubmit();
        }}
      />
      <div className="row">
        <span className="space" />
        <button type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
        <button className="primary" disabled={props.busy || !text.trim()}>
          {props.send}
        </button>
      </div>
    </form>
  );
}
