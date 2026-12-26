"""Checks the browser QR maker (static/qr.js) by running it under node and, when OpenCV is installed, decoding the result."""
import json, os, shutil, subprocess, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
QR_JS = os.path.join(HERE, "..", "static", "qr.js")
NODE = shutil.which("node")
try:
    import cv2, numpy
except ImportError:
    cv2 = None

SAMPLES = ["hi", "otpauth://totp/TuxDeck:deck@host?secret=JBSWY3DPEHPK3PXP&issuer=TuxDeck&digits=6&period=30",
           "x" * 150, "y" * 213]

def matrices(texts):
    script = ("global.window=global;global.self=global;const fs=require('fs');"
              "eval(fs.readFileSync(process.argv[1],'utf8')+';global.QR=QR');"
              "const out=JSON.parse(process.argv[2]).map(t=>QR.make(t));console.log(JSON.stringify(out));")
    run = subprocess.run([NODE, "-e", script, QR_JS, json.dumps(texts)], capture_output=True, text=True, timeout=60)
    if run.returncode:
        raise AssertionError(run.stderr)
    return json.loads(run.stdout)

@unittest.skipUnless(NODE, "node is not installed")
class QrTests(unittest.TestCase):
    def test_sizes_and_finder_patterns(self):
        for text, m in zip(SAMPLES, matrices(SAMPLES)):
            n = len(m)
            self.assertEqual((n - 17) % 4, 0, text[:20])
            for r, c in ((0, 0), (0, n - 7), (n - 7, 0)):
                for i in range(7):
                    for j in range(7):
                        edge = i in (0, 6) or j in (0, 6)
                        centre = 2 <= i <= 4 and 2 <= j <= 4
                        self.assertEqual(bool(m[r + i][c + j]), edge or centre)

    def test_too_long_is_refused(self):
        script = ("global.window=global;const fs=require('fs');eval(fs.readFileSync(process.argv[1],'utf8')+';global.QR=QR');"
                  "try{QR.make('z'.repeat(400));console.log('no error')}catch(e){console.log('error')}")
        run = subprocess.run([NODE, "-e", script, QR_JS], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.stdout.strip(), "error")

    @unittest.skipUnless(cv2, "OpenCV is not installed")
    def test_decodes_back_to_the_text(self):
        for text, m in zip(SAMPLES, matrices(SAMPLES)):
            n = len(m); scale = 8; quiet = 4
            img = numpy.full(((n + 2 * quiet) * scale,) * 2, 255, numpy.uint8)
            for r in range(n):
                for c in range(n):
                    if m[r][c]:
                        img[(r + quiet) * scale:(r + quiet + 1) * scale, (c + quiet) * scale:(c + quiet + 1) * scale] = 0
            decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
            self.assertEqual(decoded, text)

if __name__ == "__main__":
    unittest.main()
