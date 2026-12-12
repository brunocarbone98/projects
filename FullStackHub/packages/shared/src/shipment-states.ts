// Shipment state machine: the valid status transitions. The events route
// (POST /api/v1/shipments/:id/events) checks a courier's or admin's event against this map, using
// the status it read before its write, and rejects an invalid one (e.g. DELIVERED -> IN_TRANSIT).
// The label payment (POST /api/v1/shipments/:id/pay) does not use this map: it checks that the
// status it read before its write is CREATED, then writes LABEL_PAID. Neither check is atomic
// with its write, so overlapping requests on one shipment can both pass. reversePayment (wallet
// service) rewinds LABEL_PAID -> CREATED, a move outside the map. No route calls it:
// payForShipment calls it only when a generateLabel callback throws, and the pay route passes
// none; the wallet tests call it directly.

import type { ShipmentStatus } from "./enums";

/**
 * Happy path:
 *   CREATED -> LABEL_PAID -> PICKED_UP -> IN_TRANSIT -> AT_DESTINATION_HUB
 *           -> OUT_FOR_DELIVERY -> DELIVERED
 *
 * Side states: EXCEPTION (customs / bad address), RETURNED_TO_SENDER, CANCELLED.
 * Terminal states map to an empty list.
 */
export const SHIPMENT_TRANSITIONS: Readonly<Record<ShipmentStatus, readonly ShipmentStatus[]>> = {
  CREATED: ["LABEL_PAID", "CANCELLED"],
  LABEL_PAID: ["PICKED_UP", "CANCELLED"],
  PICKED_UP: ["IN_TRANSIT", "EXCEPTION"],
  IN_TRANSIT: ["AT_DESTINATION_HUB", "EXCEPTION"],
  AT_DESTINATION_HUB: ["OUT_FOR_DELIVERY", "EXCEPTION"],
  OUT_FOR_DELIVERY: ["DELIVERED", "EXCEPTION"],
  EXCEPTION: ["IN_TRANSIT", "OUT_FOR_DELIVERY", "RETURNED_TO_SENDER"],
  DELIVERED: [],
  RETURNED_TO_SENDER: [],
  CANCELLED: [],
};

/** Returns true if `to` is a legal next status from `from`. */
export function canTransition(from: ShipmentStatus, to: ShipmentStatus): boolean {
  return SHIPMENT_TRANSITIONS[from].includes(to);
}

/** The set of statuses reachable in one step from `from`. */
export function nextStatuses(from: ShipmentStatus): readonly ShipmentStatus[] {
  return SHIPMENT_TRANSITIONS[from];
}

export function isTerminalStatus(status: ShipmentStatus): boolean {
  return SHIPMENT_TRANSITIONS[status].length === 0;
}
