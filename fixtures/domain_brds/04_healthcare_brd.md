# MediCare Clinical EHR — Electronic Prescription Dispatch & Drug Safety BRD
**Version:** 5.2.0  
**Domain:** Healthcare & Life Sciences  
**Classification:** Protected Health Information (PHI) Restricted

---

## 1. Regulatory Context
MediCare complies with HL7 FHIR standards, HIPAA privacy guidelines, and clinical drug interaction alert frameworks for outpatient electronic prescribing.

## 2. Business Requirements

### BR-HLT-01: Severe Drug-Drug Interaction Hard Stop (Mandatory)
When a clinician submits an electronic prescription for a pharmaceutical compound that has an FDA Category X or severe contraindication with the patient's active medication list, the system must issue a blocking hard stop. The prescription cannot be dispatched to the pharmacy without dual-attestation signatures from the prescribing physician and chief of pharmacology.
- **Source Section:** 2.1 Clinical Decision Support
- **Boundary:** Moderate interaction alerts (Category C) may be overridden by the attending physician with a required reason code.

### BR-HLT-02: Pediatric Weight-Adjusted Dosage Threshold (Mandatory)
For all patients aged 12 years or younger, medication dosage must be calculated strictly against the latest verified patient weight (mg/kg/day). If the prescribed dosage exceeds the maximum clinical safe threshold by more than 5.0%, the order must be flagged as `DOSAGE_OUT_OF_BOUNDS` and blocked from fulfillment.
- **Source Section:** 2.2 Pediatric Safety Protocols

### BR-HLT-03: Controlled Substance Prescription Expiry (Mandatory)
Prescriptions for Schedule II controlled substances must have an absolute validity period of strictly 30 calendar days from the moment of clinician signature. The pharmacy dispensing endpoint must reject dispensing attempts at day 31.
- **Source Section:** 2.3 Regulatory Compliance

### BR-HLT-04: Patient Portal Wellness Tips (Optional)
The patient portal should display encouraging lifestyle advice and seasonal health reminders for registered patients.
- **Source Section:** 2.4 Patient Engagement
- **Ambiguity Notice:** Subjective criteria ("encouraging", "seasonal") without clinical protocol references.
