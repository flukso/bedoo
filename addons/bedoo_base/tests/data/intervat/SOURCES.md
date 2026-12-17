# Intervat XML schemas (official, unmodified)

Downloaded on 2026-12-17 from the FPS Finance technical documentation page
https://finances.belgium.be/fr/E-services/Intervat/documentation-technique
("Schémas XSD applicables à partir du 01/07/2021", Intervat version 14.x), the
current (newest) package of each. Files are byte-for-byte as in the ZIPs; two
ZIPs named their file `<name> (1).xsd`, renamed to the name the importing
schema expects. `test_intervat_schemas` checks the hashes below, so a refresh
must update this table.

| File | Schema | Source ZIP | sha256 |
|---|---|---|---|
| `NewTVA-in_v0_9.xsd` | periodic VAT return (VATConsignment) | https://finances.belgium.be/sites/default/files/downloads/NewTVA-in_v0_9-20231231.zip | `af24ea50d0d92beff6ef10be80b94a2b0f3699eff1433714c1d250cc741ea43b` |
| `NewLK-in_v0_9.xsd` | annual client listing (ClientListingConsignment) | https://finances.belgium.be/sites/default/files/downloads/NewLK-in_v0_9.zip | `ea0bdb1bf2c8f12171d077919e6a2209352bdc265b095ce90d0a0be1c8b714e0` |
| `NewICO-in_v0_9.xsd` | intra-community listing (IntraConsignment) | https://finances.belgium.be/sites/default/files/downloads/NewICO-in_v0_9.zip | `10989feaa31a5a9a54664d317ac353cf3df0edb3e4a70ff520e6386ed4c53d20` |
| `IntervatInputCommon_v0_9.xsd` | Intervat common types | https://finances.belgium.be/sites/default/files/downloads/IntervatInputCommon_v0_9-20240703.zip | `6c984643013c7b5edb6238e8034d4025f2dd7dd60e1440e149c663670274b898` |
| `IntervatIsoTypes_v0_9.xsd` | Intervat ISO types | https://finances.belgium.be/sites/default/files/downloads/IntervatIsoTypes_v0_9-20240806.zip | `508cc5a5a30ed1b51b58db943ee7ad15426475e29823b8d5b12bf5ebbfada68a` |
| `commontypes_v1.xsd` | EU fiscalis common types (imported by IntervatInputCommon) | https://finances.belgium.be/sites/default/files/downloads/commontypes_v1.zip | `bfd68320320dd80badcd58b96b6f0fb6bed2299897a86f023f74a7af6f6670a1` |
| `isotypes_v1.xsd` | ISO types (included by commontypes_v1) | https://financien.belgium.be/sites/default/files/downloads/isotypes_v1.zip | `9e239c1ac23b7641b8278c13ccee42ab905a2ec5bed0c19da687a4a10193a6fb` |

To refresh: download the newest ZIPs listed on that page, replace the files,
update this table, and run `bin/bedoo test bedoo_base`.
