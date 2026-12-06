// Tagged template helper: values become bound parameters, never inlined into the SQL text.
function sql(strings, ...values) {
  return { text: strings.reduce((acc, s, i) => acc + "$" + i + s), values };
}

module.exports = { sql };
