import Alert from "react-bootstrap/Alert";
import type { Message } from "./MessageContext";

type Props = {
  messages: Array<Message>;
  // Without it, messages can't be dismissed.
  onDismiss?: (id: number) => void;
};

export default function Messages({ messages, onDismiss }: Props) {
  return (
    <>
      {messages.map(({ id, text, variant, count }) => (
        <Alert variant={variant} onClose={() => onDismiss?.(id)} dismissible={onDismiss != null} key={id}>
          {text}
          {count > 1 && <strong> ×{count}</strong>}
        </Alert>
      ))}
    </>
  );
}
