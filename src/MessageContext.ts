import * as React from "react";

// Bootstrap alert colors: errors are red unless a message says otherwise.
export type MessageVariant = "danger" | "success" | "info";

export type Message = {
  id: number;
  text: string;
  variant: MessageVariant;
  // When it was sent, in ms since the epoch.
  sentAt: number;
  // How many times it was sent while showing.
  count: number;
};

let nextId = 0;

// The id tells messages apart as others come and go, so that screen readers
// only announce the new ones.
export function newMessage(text: string, variant: MessageVariant = "danger"): Message {
  return { id: nextId++, text, variant, sentAt: Date.now(), count: 1 };
}

// Newest first, so a new one is in view even if there are too many to fit. A
// repeat takes the place of the message it repeats, as a new one, so it's
// announced again and its time starts over.
export function addMessage(messages: Array<Message>, message: Message): Array<Message> {
  const isRepeat = (other: Message) => other.text === message.text && other.variant === message.variant;
  const count = messages.find(isRepeat)?.count ?? 0;
  return [{ ...message, count: count + 1 }, ...messages.filter((other) => !isRepeat(other))];
}

type MessageContextType = {
  pushMessage: (message: string, variant?: MessageVariant) => void;
};

export default React.createContext<MessageContextType>({
  pushMessage: () => {},
});
