import { useState } from "react";
import COURSE_BASE from "./coursePath";
import type { ID } from "./models";

type Props = {
  studentID: ID;
  // Width and height in pixels.
  size: number;
};

// Input: studentID, whose Cal 1 Card photo to show, and its size in pixels.
// Output: the photo, or seating's gray placeholder if there isn't one.
// Description: Only for staff pages: the server refuses everyone else. A failed
// photo shows the placeholder, then is tried once more, since the server skips
// C1C when it's busy. alt is empty because the name is shown right beside it.
export default function StudentPhoto({ studentID, size }: Props) {
  // Remember which student failed, so moving to another student tries again.
  const [missingPhotoID, setMissingPhotoID] = useState<ID | null>(null);
  // The student whose photo is on its one retry.
  const [retryPhotoID, setRetryPhotoID] = useState<ID | null>(null);

  // public/photo-placeholder.png is seating's server/static/img/photo-placeholder.png.
  const photoURL =
    missingPhotoID === studentID
      ? "/photo-placeholder.png"
      : `${COURSE_BASE}/api/students/${studentID}/photo` +
        (retryPhotoID === studentID ? "?retry=1" : "");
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
        setMissingPhotoID(studentID);
        // Retry once, after a random 2–8 seconds so a roster's photos don't
        // all ask the server again at the same moment.
        if (retryPhotoID !== studentID) {
          // if one retry not used
          setTimeout(
            () => {
              setRetryPhotoID(studentID); // retry used
              setMissingPhotoID(null);
            },
            2000 + Math.random() * 6000,
          );
        }
      }}
    />
  );
}
