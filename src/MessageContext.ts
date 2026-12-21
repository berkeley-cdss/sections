import * as React from "react";

// Bootstrap alert colors: errors are red unless a message says otherwise.
export type MessageVariant = "danger" | "success" | "info";

export type Message = {
  id: number;
  text: string;
  variant: MessageVariant;
};

let nextId = 0;

// The id tells messages apart as others come and go, so that screen readers
// only announce the new ones.
export function newMessage(text: string, variant: MessageVariant = "danger"): Message {
  return { id: nextId++, text, variant };
}

type MessageContextType = {
  pushMessage: (message: string, variant?: MessageVariant) => void;
};

export default React.createContext<MessageContextType>({
  pushMessage: () => {},
});
