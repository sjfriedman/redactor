/// <reference types="vite/client" />

interface SaveResult {
  saved: boolean;
  filePath?: string;
}

interface RedactApi {
  savePdf: (defaultName: string, data: Uint8Array) => Promise<SaveResult>;
}

interface Window {
  redact?: RedactApi;
}
