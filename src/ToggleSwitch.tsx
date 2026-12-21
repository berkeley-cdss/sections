import { useId, useRef, useState } from "react";
import Form from "react-bootstrap/Form";

type Props = {
  // The saved value.
  checked: boolean;
  // Return a promise if saving takes time: the switch shows the new value until
  // it settles, then the saved one again, so a failed save puts it back.
  onChange: (checked: boolean) => void | Promise<void>;
  offText?: string | null;
  onText?: string | null;
};

// A Bootstrap switch, labeled with onText/offText for its current state.
export default function ToggleSwitch({ checked: savedChecked, onChange, offText, onText }: Props) {
  const id = useId();
  // The value being saved, if any.
  const [saving, setSaving] = useState<boolean | null>(null);
  const latestSave = useRef(0);
  const checked = saving ?? savedChecked;

  const change = async (newChecked: boolean) => {
    const result = onChange(newChecked);
    if (result == null) {
      return;
    }
    const save = ++latestSave.current;
    setSaving(newChecked);
    try {
      await result;
    } finally {
      // Clicked again meanwhile, it shows that click's value until that's saved.
      if (save === latestSave.current) {
        setSaving(null);
      }
    }
  };

  return (
    <Form.Check
      type="switch"
      id={id}
      checked={checked}
      label={(checked ? onText : offText) ?? undefined}
      onChange={(e) => change(e.target.checked)}
    />
  );
}
