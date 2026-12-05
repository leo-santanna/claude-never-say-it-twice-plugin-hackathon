const { sql } = require("./query");

function findUserById(id) {
  return sql`SELECT * FROM users WHERE id = ${id}`;
}

module.exports = { findUserById };
