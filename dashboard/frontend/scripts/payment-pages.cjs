const fs = require('node:fs')
const path = require('node:path')

const dist = path.resolve(__dirname, '..', 'dist')
const shell = fs.readFileSync(path.join(dist, 'index.html'), 'utf8')
const html = shell
  .replace(/<script\b[^>]*src="https:\/\/pagead2\.googlesyndication\.com\/[^"]*"[^>]*><\/script>/g, '')
  .replace('<head>', '<head>\n    <meta name="robots" content="noindex, nofollow">\n    <meta name="referrer" content="no-referrer">')
  .replace(/<title>.*?<\/title>/, '<title>크레딧 결제 확인 · Debi &amp; Marlene</title>')

if (html.includes('src="https://pagead2.googlesyndication.com')) throw new Error('Payment page contains advertising script')
for (const route of ['success', 'fail']) {
  const directory = path.join(dist, 'payment', 'topup', route)
  fs.mkdirSync(directory, { recursive: true })
  fs.writeFileSync(path.join(directory, 'index.html'), html)
}
