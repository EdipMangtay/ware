const { contextBridge, ipcRenderer } = require('electron');

const apiPort = process.env.WARETWIN_PORT || '8765';

contextBridge.exposeInMainWorld('waretwinDesktop', {
  isElectron: true,
  apiBaseUrl: `http://127.0.0.1:${apiPort}`,
  minimize: () => ipcRenderer.send('wt:minimize'),
  maximize: () => ipcRenderer.send('wt:maximize'),
  close: () => ipcRenderer.send('wt:close'),
  toggleFullscreen: () => ipcRenderer.send('wt:fullscreen'),
  openFolder: (targetPath) => ipcRenderer.invoke('wt:open-folder', targetPath),
  savePngDataUrl: (dataUrl, defaultName) =>
    ipcRenderer.invoke('wt:save-png', { dataUrl, defaultName }),
});
