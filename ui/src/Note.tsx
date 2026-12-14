import { useState } from "react";

/** A note: closed until asked for. */
export function Note(props: {
  open: string;
  send: string;
  busy: boolean;
  id?: string;
  hint?: string;
  onSend: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  if (!open)
    return (
      <button id={props.id} onClick={() => setOpen(true)}>
        {props.open}
      </button>
    );
  return (
    <form
      className="wide"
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
        }}
      />
      <div className="row">
        <button className="go" disabled={props.busy || !text.trim()}>
          {props.send}
        </button>
        <button type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  );
}
