# Skatteetaten's A-melding v2.3 XSD, copied verbatim

From <https://www.skatteetaten.no/samarbeidspartnere/sluttbrukersystemer/a-meldingen-sbs/>
(«A-melding versjon 2.3, gjeldende dokumentasjon», file
`20240827-a-meldingen_v2_3.xsd`), fetched 2026-12-11.

- `a-meldingen_v2_3.xsd` (`targetNamespace="urn:ske:fastsetting:innsamling:a-meldingen:v2_3"`):
  the official XSD schema every A02 XML document produced by
  `myntos.amelding.xmlwriter.build_a02_xml` is validated against in
  `tests/test_amelding.py` and `tests/test_payroll_travel_variable_nav.py`
  (using both `lxml.etree.XMLSchema` and `xmllint`).

Replace verbatim when Skatteetaten publishes a new version; do not edit.
