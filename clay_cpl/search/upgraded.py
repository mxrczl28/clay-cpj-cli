"""Find Leads search and table export for companies and people."""
from ..exceptions import ClayAPIError
from ..models import SearchResult
from ._base import BaseSearch
from .dsl import query


class UpgradedSearch(BaseSearch):
    def _post(self, action, body):
        path = f"workspaces/{self.client.workspace_id}/search-dsl/{action}"
        return self.client.post(path, body)

    def _preview(self, inputs):
        # Do not put a total limit on this query. Complete previews contain
        # the actual rows, even when Clay estimates zero for a small company.
        body = {"query": query(self.ENTITY, inputs, preview=True),
                "selectMode": "preview", "userQueryHasLimit": False}
        try:
            result = self._post("query", body)
        except ClayAPIError as exc:
            if (exc.status_code == 400 and inputs.get("company_identifier")
                    and "No matching companies found for the provided identifiers" in str(exc)):
                return [], 0, False
            raise
        rows = result["rows"]
        if result.get("rowCount") != len(rows):
            raise ClayAPIError("Missing or incomplete upgraded search preview")
        if result.get("previewCoverage") == "complete":
            return rows, len(rows), False
        estimate = result.get("totalCount")
        if result.get("previewCoverage") != "partial" or type(estimate) is not int or estimate < 0:
            raise ClayAPIError("Missing or invalid upgraded search coverage or estimate")
        return rows, max(len(rows), estimate), True

    def count(self, identifiers, filters):
        """Use actual matches when complete and Clay's estimate otherwise."""
        return self._preview(self.build_inputs(identifiers, filters, None))[1]

    def _run_preview(self, identifiers, filters, limit, on_progress, auto=False):
        inputs = self.build_inputs(identifiers, filters, None)
        rows, count, partial = self._preview(inputs)
        cap = min(50, limit if limit is not None else 50, inputs.get("limit") or 50)
        if partial and auto and len(rows) < cap:
            raise ClayAPIError(f"Partial preview returned only {len(rows)} of {cap} requested rows. "
                               "Use --mode full for a table import or --mode preview for a sample.")
        records = [self.parse_preview_record(dict(r, **{self.ID_PATH: r["id"]})) for r in rows[:cap]]
        on_progress(f"Preview: {len(records)} rows, {'about ' if partial else ''}{count} matches.")
        return SearchResult(records=records, total_count=count, mode="preview", entity=self.ENTITY)

    def _preview_search(self, identifiers, filters, limit):
        result = self._run_preview(identifiers, filters, limit, lambda _: None)
        return None, result.records, result.total_count

    def _start_full(self, identifiers, filters, limit, on_progress):
        inputs = self.build_inputs(identifiers, filters, None)
        statement = query(self.ENTITY, inputs, limit)
        _, count, _ = self._preview(inputs)
        if not count:
            raise ClayAPIError("No matching records. No Clay table created.")
        if min(count, limit or count, inputs.get("limit") or count) > 50000:
            raise ClayAPIError(f"{count} matches exceed Clay's 50,000-row table limit. "
                               "Split the filters or set --limit explicitly.")
        on_progress(f"Upgraded search: about {count} matches before the requested limit...")
        meta = self._post("send-to-table", {"dslQuery": statement, "tableName": self.FIELD_NAME})
        return meta

    def fetch_records(self, fetcher, manager, table_id, view_id, limit=None):
        # Older tables and arbitrary user tables still use named columns.
        # Only the new source payload supplies company domains for people.
        fields = self.client.get(f"tables/{table_id}")["table"]["fields"]
        if not any(f["id"] == self.FIELD_ID for f in fields):
            return super().fetch_records(fetcher, manager, table_id, view_id, limit)
        if not any("social_urls.linkedin" in ((f.get("typeSettings") or {}).get("formulaText") or "")
                   for f in fields):
            # A user may remove the LinkedIn column. Check the source to
            # distinguish this case from a pre-upgrade CPJ table.
            source = next(f for f in fields if f["id"] == self.FIELD_ID)
            sources = (source.get("typeSettings") or {}).get("sourceIds") or []
            if not any(self.client.get(f"sources/{sid}")["typeSettings"].get("actionKey") ==
                       "run-search-dsl-export-to-s3" for sid in sources):
                return super().fetch_records(fetcher, manager, table_id, view_id, limit)
        ids = fetcher.get_record_ids(table_id, view_id)[:limit]
        raw = fetcher.bulk_fetch(table_id, ids, source_field=self.FIELD_ID)
        return [self._parse_source(self._payload(row)) for row in raw]

    def _payload(self, row):
        cell = row["cells"].get(self.FIELD_ID) or {}
        return (cell.get("externalContent") or {}).get("fullValue") or {}

    def _parse_source(self, data):
        metadata = data.get("clay_metadata") or {}
        location = data.get("primary_location") or data.get("structured_location") or {}
        place = ", ".join(location[key] for key in ("city", "state_or_province", "country") if location.get(key))
        linkedin = (data.get("social_urls") or {}).get("linkedin")
        if self.ENTITY == "companies":
            if not metadata.get("clay_company_id"):
                raise ClayAPIError("Missing Clay company ID in source row")
            return self.parse_preview_record(dict(
                data, clay_company_id=metadata["clay_company_id"], linkedin_url=linkedin,
                country=location.get("country"), location=place, industries=data.get("industry"),
            ))
        if not metadata.get("clay_profile_id"):
            raise ClayAPIError("Missing Clay profile ID in source row")
        role = data.get("matched_experience") or {}
        company = role.get("company") or {}
        return self.parse_preview_record(dict(
            data, profile_id=metadata["clay_profile_id"], url=linkedin, location_name=place,
            latest_experience_title=role.get("title"), latest_experience_company=company.get("name"),
            latest_experience_start_date=role.get("start_date"), domain=company.get("domain"),
            company_record_id=metadata.get("company_record_id"), company_table_id=metadata.get("company_table_id"),
        ))
