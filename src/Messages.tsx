import { useEffect, useRef, useState } from "react";
import Alert from "react-bootstrap/Alert";
import type { Message } from "./MessageContext";

// How long messages other than errors show. Errors stay until they're closed,
// so that no one misses one.
const SHOW_MS = 30_000;

type Props = {
  messages: Array<Message>;
  // Without it, messages can't be dismissed, and don't go away.
  onDismiss?: (id: number) => void;
};

export default function Messages({ messages, onDismiss }: Props) {
  return (
    <>
      {messages.map((message) => (
        <MessageAlert message={message} onDismiss={onDismiss} key={message.id} />
      ))}
    </>
  );
}

function MessageAlert({ message, onDismiss }: { message: Message; onDismiss?: (id: number) => void }) {
  const { id, text, variant, count } = message;
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const remaining = useRef(SHOW_MS);

  const running = onDismiss != null && variant !== "danger" && !hovered && !focused;
  useEffect(() => {
    if (!running) {
      return;
    }
    const start = Date.now();
    const timeout = setTimeout(() => onDismiss(id), remaining.current);
    return () => {
      clearTimeout(timeout);
      remaining.current -= Date.now() - start;
    };
  }, [running, onDismiss, id]);

  return (
    <Alert
      variant={variant}
      onClose={() => onDismiss?.(id)}
      dismissible={onDismiss != null}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
    >
      {text}
      {count > 1 && <strong> ×{count}</strong>}
    </Alert>
  );
}
