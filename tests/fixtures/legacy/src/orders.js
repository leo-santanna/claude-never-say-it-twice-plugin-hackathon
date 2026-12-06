const { fetchUser } = require("./users");
function orderOwner(order) {
  return fetchUser(order.userId);
}
module.exports = { orderOwner };
