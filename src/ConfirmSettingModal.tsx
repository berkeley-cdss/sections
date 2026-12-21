import Button from "react-bootstrap/Button";
import Modal from "react-bootstrap/Modal";

type Props = {
  show: boolean;
  // The type of section that's turned off, e.g. "Discussion".
  sectionType: string;
  // The setting's label on the Admin page.
  label: string;
  onConfirm: () => void;
  onClose: () => void;
};

// Asks before letting people change sections of a type that's turned off.
export default function ConfirmSettingModal({ show, sectionType, label, onConfirm, onClose }: Props) {
  return (
    <Modal show={show} onHide={onClose} aria-labelledby="confirm-setting-title">
      <Modal.Header closeButton>
        <Modal.Title id="confirm-setting-title">{sectionType} sections are turned off</Modal.Title>
      </Modal.Header>
      <Modal.Body>
        <p>
          This course has {sectionType.toLowerCase()} sections turned off, so they aren&rsquo;t in the nav bar.
          People who have a link to them could still use what this setting allows:
        </p>
        <p>
          <b>{label}</b>
        </p>
        <p className="mb-0">Are you sure you want to turn this on even though the section type is unavailable?</p>
      </Modal.Body>
      <Modal.Footer>
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="danger" onClick={onConfirm}>
          Turn on anyway
        </Button>
      </Modal.Footer>
    </Modal>
  );
}
