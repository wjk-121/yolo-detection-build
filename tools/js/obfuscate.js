// 构建期前端 JS 保护：字符串数组编码（轻量档）。
//
// 用法：node obfuscate.js <input.js> <output.js>
//
// 安全约束（改动前务必读开发者手册 §4.12）：
//   * renameGlobals:false  —— index.html 里有 147 个内联事件处理器直接调用
//     顶层函数名（如 onclick="go(...)"），全局名一旦被改，界面按钮全废。
//   * renameProperties:false —— 361 个 CSS 类名与 DOM 属性名被 JS 以字符串
//     引用，属性重命名会静默破坏功能。
//   * 不开 controlFlowFlattening / deadCodeInjection —— 本平台是实时视频
//     检测前端，控制流平坦化会明显拖慢 Canvas / 视频帧处理。
//   * 不开 selfDefending / debugProtection —— 客户机上要能用 DevTools 排障。
//   * 只做 stringArray + base64 编码，把「打开就能读」的明文字符串变成
//     运行时解码表；体积约 +10%，运行开销可忽略。
const JavaScriptObfuscator = require('javascript-obfuscator');
const fs = require('fs');

const [, , input, output] = process.argv;
if (!input || !output) {
  console.error('usage: node obfuscate.js <input.js> <output.js>');
  process.exit(2);
}

const src = fs.readFileSync(input, 'utf8');
const result = JavaScriptObfuscator.obfuscate(src, {
  compact: true,
  renameGlobals: false,
  renameProperties: false,
  stringArray: true,
  stringArrayThreshold: 0.75,
  stringArrayEncoding: ['base64'],
  stringArrayCallsTransform: false,
  controlFlowFlattening: false,
  deadCodeInjection: false,
  selfDefending: false,
  debugProtection: false,
  disableConsoleOutput: false,
  transformObjectKeys: false,
  numbersToExpressions: false,
  unicodeEscapeSequence: false,
  identifierNamesGenerator: 'hexadecimal',
});

const code = result.getObfuscatedCode();
fs.writeFileSync(output, code);
console.log('OBFUSCATE_OK ' + Buffer.byteLength(src) + '->' + Buffer.byteLength(code));
