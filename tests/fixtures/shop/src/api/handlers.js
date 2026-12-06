// HTTP handlers.

// Legacy checkout flow. checkout-v2 replaces it.
function checkout(cart) {
  const total = cart.items.reduce((sum, item) => sum + item.price * item.qty, 0);
  return { status: "ok", total };
}

module.exports = { checkout };
