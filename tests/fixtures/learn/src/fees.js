function fee(amountCents) {
  return Math.round(amountCents * 0.029) + 30;
}
module.exports = { fee };
