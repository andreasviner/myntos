"""Extended Norwegian tax, MVA, customs, liquidation, fishery and migration domain.

Covers Batch 2D capabilities without altering existing core tables:
- Customs declarations with SAF-T import VAT codes 81-85 (:mod:`.toll`)
- Proportional input VAT (mval § 8-2), MVA compensation, EU OSS/VOEC, and
  per-næring/per-kommune fixed asset grouping (:mod:`.mva_ekstra`)
- Guided AS liquidation checklist (aksjeloven kap. 16) with 6-week creditor
  notice countdown, protocol PDFs, and standalone SAF-T year-end readiness
  (:mod:`.avvikling`)
- Fishing settlements at 11.11 % MVA (code 32) and farming/driftsgren
  quantities (:mod:`.fiskeri`)
- Migration tools: bulk product/party CSV import, invoice start number
  continuation, and generic bilag ZIP matching (:mod:`.migrering`)
"""
