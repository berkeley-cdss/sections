import { useState } from "react";
import COURSE_BASE from "./coursePath";
import type { ID } from "./models";

type Props = {
  studentID: ID;
  // Width and height in pixels.
  size: number;
};

// public/photo-placeholder.png is seating's server/static/img/photo-placeholder.png.
const PLACEHOLDER = "/photo-placeholder.png";

// Seconds before each retry of a photo that failed to load. Together they last
// longer than the server's pause after C1C fails a few times in a row
// (PAUSE_AFTER_FAILURE, 60 seconds), so photos fill in once it ends. After the
// last, the placeholder stays.
const RETRY_DELAYS = [5, 15, 45, 90];

// Input: studentID, whose Cal 1 Card photo to show, and its size in pixels.
// Output: the photo, or seating's gray placeholder if there isn't one.
// Description: Staff may see any student's photo, and a student only their
// own (on their History page): the server refuses anything else. For a
// student without a photo, the server redirects to the placeholder, which loads,
// so nothing more is asked. A photo that fails to load (503: C1C busy, paused or
// failing) shows the placeholder and is tried again after RETRY_DELAYS. alt is
// empty because the name is shown right beside it.
export default function StudentPhoto({ studentID, size }: Props) {
  // How many times this student's photo has been retried. Kept with the student
  // it's for, so moving to another student starts again.
  const [retries, setRetries] = useState({ studentID, count: 0 });
  const retryCount = retries.studentID === studentID ? retries.count : 0;
  // The student whose photo is waiting to be retried, showing the placeholder.
  const [waitingID, setWaitingID] = useState<ID | null>(null);

  const photoURL =
    waitingID === studentID
      ? PLACEHOLDER
      : `${COURSE_BASE}/api/students/${studentID}/photo` +
        // A new URL, so the browser asks again rather than reuse the failure.
        (retryCount > 0 ? `?retry=${retryCount}` : "");
  return (
    <img
      src={photoURL}
      alt=""
      // As on seating's seat maps: photos far below the screen load as you scroll near them.
      loading="lazy"
      // Draw the rest of the page without waiting for the photo to be unpacked.
      decoding="async"
      width={size}
      height={size}
      className="rounded flex-shrink-0"
      style={{ objectFit: "cover" }}
      onError={() => {
        if (waitingID === studentID) {
          return; // the placeholder itself failed; nothing to retry
        }
        setWaitingID(studentID);
        if (retryCount < RETRY_DELAYS.length) {
          // Up to a quarter sooner or later, so a roster's photos don't all
          // ask the server again at the same moment.
          const delay = RETRY_DELAYS[retryCount] * 1000 * (0.75 + Math.random() * 0.5);
          setTimeout(() => {
            setRetries({ studentID, count: retryCount + 1 });
            setWaitingID((id) => (id === studentID ? null : id));
          }, delay);
        }
      }}
    />
  );
}
