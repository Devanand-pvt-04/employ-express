import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import react from '@vitejs/plugin-react'
import { zipSync } from 'fflate'
import { defineConfig, type Plugin } from 'vite'

const ZIP = 'employexpress-extension.zip'

/** The browser extension (web/extension) as a download at /employexpress-extension.zip. */
function extensionZip(): Plugin {
  const root = join(import.meta.dirname, 'extension')
  // Files sit at the top of the zip: Windows and macOS each unzip it into a folder of its own.
  const pack = () => {
    const files: Record<string, Uint8Array> = {}
    for (const name of readdirSync(root, { recursive: true, encoding: 'utf8' })) {
      const path = join(root, name)
      if (statSync(path).isFile()) {
        files[relative(root, path).split(sep).join('/')] = readFileSync(path)
      }
    }
    return zipSync(files)
  }
  return {
    name: 'extension-zip',
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: ZIP, source: pack() })
    },
    configureServer(server) {
      server.middlewares.use(`/${ZIP}`, (_req, res) => {
        res.setHeader('Content-Type', 'application/zip')
        res.end(pack())
      })
    },
  }
}

// In dev, the UI runs on :5173 and forwards /api to the FastAPI backend.
export default defineConfig({
  plugins: [react(), extensionZip()],
  server: {
    proxy: {
      '/api': process.env.VITE_API_PROXY ?? 'http://localhost:8000',
    },
  },
})
