const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("redact", {
  savePdf: (defaultName, data) => ipcRenderer.invoke("save-pdf", defaultName, data),
});
