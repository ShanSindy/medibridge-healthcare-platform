/**
 * Educational protocol examples shown on the FHIR Explorer and HL7 Integration pages.
 *
 * These are documentation, not data: they are displayed only as labelled code samples, are never
 * returned by a service or parsed as an API result, and share no value with the synthetic clinical
 * datasets in data/demo (build-separation.test.ts enforces both). Every identifying value is an
 * obvious placeholder ("Example", "EXAMPLE-0001").
 */

export const FHIR_EXAMPLE_REQUEST = `GET /fhir/Patient?family=Example
Accept: application/fhir+json
Authorization: Bearer <token>`

export const FHIR_EXAMPLE_RESPONSE = `{
  "resourceType": "Bundle",
  "type": "searchset",
  "total": 1,
  "entry": [
    {
      "resource": {
        "resourceType": "Patient",
        "id": "1",
        "name": [{ "family": "Example", "given": ["Pat"] }],
        "gender": "unknown",
        "birthDate": "1980-01-01"
      }
    }
  ]
}`

export const HL7_EXAMPLE_MESSAGE = `MSH|^~\\&|EXAMPLE_APP|EXAMPLE_FACILITY|MEDIBRIDGE|MEDIBRIDGE|20260101090000||ADT^A04|EXAMPLE0001|P|2.5.1
EVN|A04|20260101090000
PID|1||EXAMPLE-0001^^^MEDIBRIDGE^MR||Example^Pat||19800101|U
PV1|1|O`

/** Every example, for the build-separation check. */
export const EDUCATIONAL_EXAMPLES = [FHIR_EXAMPLE_REQUEST, FHIR_EXAMPLE_RESPONSE, HL7_EXAMPLE_MESSAGE] as const
