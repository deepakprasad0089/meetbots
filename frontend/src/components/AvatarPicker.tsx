import { useRef, useState } from "react";
import Avatar, { PRESETS } from "./Avatar";

async function toDataUrl(file: File): Promise<string> {
  const bmp = await createImageBitmap(file);
  const size = 160;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const side = Math.min(bmp.width, bmp.height);
  canvas.getContext("2d")!.drawImage(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side, 0, 0, size, size);
  return canvas.toDataURL("image/jpeg", 0.82);
}

export default function AvatarPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);

  const upload = async (file?: File) => {
    if (!file) return;
    try {
      onChange(await toDataUrl(file));
      setError(null);
    } catch {
      setError("Couldn't read that image. Try a JPEG or PNG.");
    }
  };

  return (
    <div className="picker">
      <Avatar value={value} size={84} />
      <div className="picker-side">
        <span className="picker-label">Choose an avatar</span>
        <div className="picker-grid" role="radiogroup" aria-label="Avatar">
          {PRESETS.map((_, i) => {
            const v = `preset:${i}`;
            return (
              <button
                type="button" key={v} role="radio" aria-checked={value === v} aria-label={`Avatar ${i + 1}`}
                className={value === v ? "pick on" : "pick"} onClick={() => onChange(v)}
              >
                <Avatar value={v} size={38} />
              </button>
            );
          })}
        </div>
        <button type="button" className="link" onClick={() => fileRef.current?.click()}>Upload your own image</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={(e) => upload(e.target.files?.[0])} />
        {error && <small className="err">{error}</small>}
      </div>
    </div>
  );
}
