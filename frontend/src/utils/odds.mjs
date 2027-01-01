const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** Decimal multiplier for American odds, or null when they are not American. */
export function americanToDecimal(odds) {
  const value = Number.parseFloat(odds);
  if (!Number.isFinite(value) || Math.abs(value) < 100) return null;
  return value > 0 ? 1 + value / 100 : 1 + 100 / -value;
}

export function decimalToAmerican(decimal) {
  return Math.round(decimal >= 2 ? (decimal - 1) * 100 : -100 / (decimal - 1));
}

/** Amount paid back on a win, stake included. Zero when the odds are unusable. */
export function americanPayout(amount, odds) {
  const decimal = americanToDecimal(odds);
  return decimal === null ? 0 : (Number.parseFloat(amount) || 0) * decimal;
}

export function formatAmerican(odds) {
  const value = Number.parseFloat(odds);
  return value > 0 ? `+${value}` : `${value}`;
}

/** The API stores statuses in upper case and the full return as potential_win. */
export function normalizeBets(bets) {
  return (bets || []).map((bet) => ({
    ...bet,
    status: bet.status?.toLowerCase(),
    payout: bet.payout ?? bet.potential_win ?? americanPayout(bet.amount, bet.odds),
  }));
}

/**
 * The ID the backend can look a leg up by: its own event UUID, or the pipeline
 * match number. Null when the leg has neither, so no ID is ever made up.
 */
export function legReference(id) {
  if (typeof id === 'string' && UUID.test(id)) return { event_id: id };
  const match = Number(id);
  return id !== '' && Number.isSafeInteger(match) && match > 0 ? { match_id: match } : null;
}

/** Request body for the parlay calculator. Throws when a leg has no known game. */
export function parlayPayload(bets, stake) {
  return {
    bets: bets.map((bet) => {
      const reference = legReference(bet.event_id);
      if (!reference) throw new Error(`No game found for ${bet.team}. Remove it and add it again.`);
      return {
        ...reference,
        team: bet.team,
        odds: Number.parseFloat(bet.odds),
        // The form asks for a percentage; the API takes 0 to 1.
        win_prob: bet.win_prob ? Number.parseFloat(bet.win_prob) / 100 : null,
        bet_type: bet.bet_type,
        selection: bet.selection,
      };
    }),
    stake: Number.parseFloat(stake),
  };
}
