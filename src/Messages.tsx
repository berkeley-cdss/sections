import Alert from "react-bootstrap/Alert";
import type { Message } from "./MessageContext";

type Props = {
  messages: Array<Message>;
  // Without it, messages can't be dismissed.
  onChange?: (messages: Array<Message>) => void;
};

export default function Messages({ messages, onChange }: Props) {
  const hideMessage = (id: number) =>
    onChange?.(messages.filter((message) => message.id !== id));
  return (
    <>
      {messages.map((message) => (
        <Alert
          variant={message.variant}
          onClose={() => hideMessage(message.id)}
          dismissible={onChange != null}
          key={message.id}
        >
          {message.text}
        </Alert>
      ))}
    </>
  );
}
