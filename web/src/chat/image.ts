export interface FitSize {
  width: number;
  height: number;
}

/** The size to draw at so the longest side is at most maxSide, never upscaling. */
export function fitWithin(width: number, height: number, maxSide = 2048): FitSize {
  const longest = Math.max(width, height);
  if (longest === 0 || longest <= maxSide) return { width, height };
  const scale = maxSide / longest;
  return {
    width: Math.max(1, Math.round(width * scale)),
    height: Math.max(1, Math.round(height * scale)),
  };
}

/** Read a photo, resize it to at most maxSide on the longest side, return bare base64 JPEG. */
export async function resizeToJpeg(file: File, maxSide = 2048, quality = 0.85): Promise<string> {
  const bitmap = await createImageBitmap(file);
  try {
    const { width, height } = fitWithin(bitmap.width, bitmap.height, maxSide);
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (context === null) throw new Error("Could not resize the photo.");
    context.drawImage(bitmap, 0, 0, width, height);
    const blob = await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(
        (encoded) =>
          encoded ? resolve(encoded) : reject(new Error("Could not encode the photo.")),
        "image/jpeg",
        quality,
      );
    });
    return toBase64(await blob.arrayBuffer());
  } finally {
    bitmap.close();
  }
}

function toBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...Array.from(bytes.subarray(offset, offset + 0x8000)));
  }
  return btoa(binary);
}
