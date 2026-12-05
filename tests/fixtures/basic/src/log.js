// Project logger: production log collection reads from here.
function log(level, message) {
  process.stdout.write(`[${level}] ${message}\n`);
}

module.exports = { log };
