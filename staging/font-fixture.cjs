// Test-only mock for Next's webpack Google Fonts loader. No font requests go online.
// Set OMNI_TEST_FONT to an installed .ttf, or use the system DejaVu font on Linux.
const ttf = process.env.OMNI_TEST_FONT || '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf';
module.exports = new Proxy({}, { get(_obj,key){
  if (typeof key !== 'string' || !key.startsWith('https://fonts.googleapis.com/css2?')) return undefined;
  const family = new URL(key).searchParams.get('family').split(':')[0];
  return '/* latin */\n@font-face {\n font-family: "' + family + '";\n font-style: normal;\n font-weight: 100 900;\n src: url(' + ttf + ') format("truetype");\n}';
}});
