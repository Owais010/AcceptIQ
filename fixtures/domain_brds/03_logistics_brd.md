# FleetFlow Global Freight & Last-Mile Dispatch — SLA & Routing Rules BRD
**Version:** 4.0.1  
**Domain:** Supply Chain & Logistics  
**Classification:** Operational Internal

---

## 1. System Scope
FleetFlow orchestrates automated carrier selection, cold-chain temperature thresholds, and missed SLA penalty calculations for B2B freight distribution.

## 2. Business Requirements

### BR-LOG-01: Cold-Chain Sensor Temperature Breach Alert (Mandatory)
If any IoT temperature sensor inside a refrigerated container reports an ambient temperature exceeding 4.0°C (39.2°F) for three consecutive readings spanning 15 minutes, the system must trigger an immediate dispatch halt, lock shipment custody, and notify the compliance auditor within 60 seconds.
- **Source Section:** 2.1 Perishable Freight Safety
- **Boundary:** Transient temperature spikes of less than 5 minutes that self-correct below 4.0°C do not trip a dispatch lock.

### BR-LOG-02: Next-Day Air Cutoff and Surcharge (Mandatory)
All parcels designated for Next-Day Air must receive their physical warehouse dock scan before 18:00:00 local dispatch facility time. Parcels scanned at 18:00:01 or later must be automatically routed to Priority Ground, and the air surcharge of INR 350.00 must be credited back to the merchant account.
- **Source Section:** 2.2 Carrier Dispatch Schedules

### BR-LOG-03: Heavy Vehicle Route Weight Limits (Mandatory)
Vehicles with gross weight exceeding 16.5 metric tonnes must not be routed across urban tertiary roads or bridges with class B load ratings. The route optimization engine must reject navigation plans traversing restricted infrastructure.
- **Source Section:** 2.3 Municipal Fleet Compliance

### BR-LOG-04: Driver Fatigue Comfort Suggestions (Optional)
Drivers should take relaxing rest breaks in comfortable surroundings when driving long highway distances.
- **Source Section:** 2.4 Operator Wellness
- **Ambiguity Notice:** Non-quantified guidelines ("relaxing", "comfortable") without mandatory telematics enforcement triggers or duration limits.
