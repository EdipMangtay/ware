const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const net = require('net');
const path = require('path');

// Force discrete NVIDIA RTX GPU + Hardware WebGPU + Zero-Copy GPU Rasterization
app.commandLine.appendSwitch('force_high_performance_gpu');
app.commandLine.appendSwitch('ignore-gpu-blocklist');
app.commandLine.appendSwitch('enable-unsafe-webgpu');
app.commandLine.appendSwitch('enable-gpu-rasterization');
app.commandLine.appendSwitch('enable-zero-copy');

const DESKTOP_ROOT = path.resolve(__dirname, '..');
const PYTHON_EXE = path.join(DESKTOP_ROOT, '.venv', 'Scripts', 'python.exe');
const BACKEND_SCRIPT = path.join(DESKTOP_ROOT, 'simulator', 'server.py');

let mainWindow = null;
let pyProc = null;
let activePort = 8765;

function findFreePort(startPort) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.on('error', () => resolve(findFreePort(startPort + 1)));
    server.listen(startPort, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function waitForBackend(port, timeoutMs = 25000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      const req = http.get(`http://127.0.0.1:${port}/api/health`, (res) => {
        if (res.statusCode === 200) {
          res.resume();
          resolve();
        } else {
          res.resume();
          retry();
        }
      });
      req.on('error', retry);
      req.setTimeout(1000, () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() - start > timeoutMs) {
        reject(new Error(`Yerel Python simülasyon motoru port ${port} üzerinde zamanında başlamadı.`));
        return;
      }
      setTimeout(tick, 250);
    };
    tick();
  });
}

function startPythonBackend(port) {
  const pyBin = fs.existsSync(PYTHON_EXE) ? PYTHON_EXE : 'python';
  const env = {
    ...process.env,
    WARETWIN_PORT: String(port),
    PYTHONUNBUFFERED: '1',
  };
  pyProc = spawn(pyBin, [BACKEND_SCRIPT], {
    cwd: DESKTOP_ROOT,
    env,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  pyProc.stdout.on('data', (d) => process.stdout.write(`[py] ${d}`));
  pyProc.stderr.on('data', (d) => process.stderr.write(`[py-err] ${d}`));
  pyProc.on('exit', (code) => {
    console.log(`[waretwin] Python engine exited with code ${code}`);
    pyProc = null;
  });
}

function stopPythonBackend() {
  if (!pyProc) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(pyProc.pid), '/f', '/t'], { windowsHide: true });
    } else {
      pyProc.kill('SIGTERM');
    }
  } catch {
    // ignore
  }
  pyProc = null;
}

async function createMainWindow() {
  activePort = await findFreePort(8765);
  process.env.WARETWIN_PORT = String(activePort);
  startPythonBackend(activePort);

  mainWindow = new BrowserWindow({
    width: 1620,
    height: 980,
    minWidth: 1180,
    minHeight: 720,
    frame: false,
    backgroundColor: '#070b11',
    title: 'WareTwin Desktop Studio — RTX Digital Twin',
    show: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
    },
  });

  const logPath = path.join(DESKTOP_ROOT, 'results', 'desktop_app.log');
  fs.mkdirSync(path.dirname(logPath), { recursive: true });
  const writeLog = (msg) => {
    try {
      fs.appendFileSync(logPath, `[${new Date().toISOString()}] ${msg}\n`);
    } catch {}
  };
  writeLog(`Starting WareTwin Desktop Studio on port ${activePort}`);

  mainWindow.webContents.on('console-message', (_e, level, message) => {
    if (level >= 2) writeLog(`renderer[lvl=${level}]: ${message}`);
  });
  mainWindow.webContents.on('did-finish-load', () => {
    writeLog('did-finish-load OK');
    mainWindow.maximize();
    mainWindow.show();
    mainWindow.focus();
  });
  mainWindow.webContents.on('did-fail-load', (_e, code, desc) => {
    writeLog(`did-fail-load code=${code} desc=${desc}`);
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  try {
    await waitForBackend(activePort, 25000);
    const devUrl = process.env.WARETWIN_DEV_URL;
    await mainWindow.loadURL(devUrl || `http://127.0.0.1:${activePort}/`);
  } catch (err) {
    dialog.showErrorBox('WareTwin Başlatma Hatası', String(err));
    app.quit();
  }
}

ipcMain.on('wt:minimize', () => mainWindow?.minimize());
ipcMain.on('wt:maximize', () => {
  if (!mainWindow) return;
  if (mainWindow.isMaximized()) mainWindow.unmaximize();
  else mainWindow.maximize();
});
ipcMain.on('wt:fullscreen', () => {
  if (!mainWindow) return;
  mainWindow.setFullScreen(!mainWindow.isFullScreen());
});
ipcMain.on('wt:close', () => mainWindow?.close());

ipcMain.handle('wt:open-folder', async (_evt, targetPath) => {
  if (targetPath && fs.existsSync(targetPath)) {
    shell.showItemInFolder(targetPath);
  } else {
    shell.openPath(path.join(DESKTOP_ROOT, 'exports'));
  }
});

ipcMain.handle('wt:save-png', async (_evt, { dataUrl, defaultName }) => {
  const exportsDir = path.join(DESKTOP_ROOT, 'exports');
  fs.mkdirSync(exportsDir, { recursive: true });
  const { canceled, filePath } = await dialog.showSaveDialog(mainWindow, {
    title: 'WareTwin Yüksek Çözünürlüklü PNG Kaydet',
    defaultPath: path.join(exportsDir, defaultName || 'waretwin-rtx.png'),
    filters: [{ name: 'PNG Image', extensions: ['png'] }],
  });
  if (canceled || !filePath) return { saved: false };
  const base64 = dataUrl.replace(/^data:image\/png;base64,/, '');
  fs.writeFileSync(filePath, Buffer.from(base64, 'base64'));
  return { saved: true, path: filePath };
});

app.whenReady().then(createMainWindow);

app.on('window-all-closed', () => {
  stopPythonBackend();
  app.quit();
});

app.on('before-quit', () => {
  stopPythonBackend();
});
