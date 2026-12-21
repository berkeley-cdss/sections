import { useCallback, useContext } from "react";
import COURSE_BASE from "./coursePath";
import post, { RequestError, type APIResponse } from "./post";
import MessageContext from "./MessageContext";

// Handles the server refusing a request. Returns whether it did; if not, the
// server's message is shown.
export type FailureHandler = (resp: APIResponse, args: { [key: string]: unknown }) => boolean;

// The server's JSON response for each API method varies, so callers type it.
export default function useAPI(
  method: string,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  callback?: ((data: any) => unknown) | null,
  onFailure?: FailureHandler
) {
  const { pushMessage } = useContext(MessageContext);

  return useCallback(
    async (args: { [key: string]: unknown } = {}) => {
      let resp;
      try {
        resp = await post(`${COURSE_BASE}/api/${method}`, args, true);
      } catch (e) {
        console.error(e);
        pushMessage(e instanceof RequestError ? e.message : "Something went wrong sending your request.");
        return;
      }
      if (!resp.success) {
        if (onFailure?.(resp, args)) {
          return;
        }
        pushMessage(resp.message ?? "Unknown error.");
        return;
      }
      try {
        callback?.(resp.data);
      } catch (e) {
        // The server did its part; showing the result failed.
        console.error(e);
        pushMessage("Your request went through, but this page couldn't show the result. Reload the page.");
      }
    },
    [method, callback, onFailure, pushMessage]
  );
}
