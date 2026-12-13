// Load a private CommonJS function from the checkout with local dependency stubs.
function loadCodePilotFunction(file, symbol, stubs) {
  const fs = require('node:fs')
  const path = require('node:path')
  const vm = require('node:vm')
  const { createRequire } = require('node:module')
  if (!/^[A-Za-z_$][\w$]*$/.test(symbol)) throw new Error('Expected a function name')
  const filename = path.resolve(file)
  const requireFromModule = createRequire(filename)
  const moduleObject = { exports: {} }
  const context = {
    module: moduleObject, exports: moduleObject.exports, __filename: filename, __dirname: path.dirname(filename),
    require: id => Object.hasOwn(stubs, id) ? stubs[id] : requireFromModule(id),
    Buffer, TextEncoder, TextDecoder, URL, console, process, setTimeout, clearTimeout,
  }
  return vm.runInNewContext(fs.readFileSync(filename, 'utf8') + '\n;' + symbol, context, { filename })
}
