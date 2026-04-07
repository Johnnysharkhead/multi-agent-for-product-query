import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv
from langchain_community.tools import tool

from ._api_session import get_pia_session

load_dotenv()


@tool
def filter_salesunit_based_on_parent(salesunit_scope_conditions: str) -> list[Dict[str, str]]:
    """
    Input: string itemId of Product/ProductVariant

    Flow: /search full-tree -> keep SalesUnit only -> /items/{salesunit_id} -> part number

    Output: [{"name": "<SalesUnit name>", "part_number": "<part number>"}, ...]
    """
    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))

    fetcher = SalesUnitPartNumberFetcher(config)

    try:
        return fetcher.fetch_salesunits_with_part_number(salesunit_scope_conditions)
    except Exception as e:
        return [{"name": "Error", "part_number": str(e)}]
    finally:
        fetcher.close()


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None


class SalesUnitPartNumberFetcher:

    def __init__(self, config: Optional[APIConfig] = None):
        self.config = config or APIConfig()
        self.session = get_pia_session()



    def fetch_salesunits_with_part_number(self, parent_item_id: str) -> list[Dict[str, str]]:

        parent_item_id = str(parent_item_id).strip() # get the parent itemId

        if not parent_item_id:
            raise ValueError("salesunit_scope_conditions must be a non-empty itemId string.")

        search_url = f"{self.config.base_url}/search"
        search_params = {
            "id": parent_item_id,
            "vendorType": "Axis",
            "includesubcategories": "true",
            "depth": "8",
            "subNodesAsRoot": "false",
        }

        tree_payload = self._fetch_with_retry(search_url, search_params)



        # once we get the tree structure, we need to flatten it first to get all nodes, then filter out SalesUnit nodes, and for each SalesUnit node, we call /items/{salesunit_id} to get the part number.
        all_nodes = self._flatten_tree_nodes(tree_payload)

        sales_units = [node for node in all_nodes if node.get("type") == "SalesUnit"]

        results: list[Dict[str, str]] = []

        for node in sales_units:
            salesunit_id = node.get("id")
            if not salesunit_id:
                continue

            item_detail_url = f"{self.config.base_url}/items/{salesunit_id}"
            detail = self._fetch_with_retry(item_detail_url)

            results.append({
                "name": str(node.get("name", "")),
                "part_number": self._extract_part_number(detail),
            })

        return results


    def _extract_part_number(self, payload: Any) -> str:
        if not isinstance(payload, dict):
            return "N/A"

        candidates = [
            payload.get("partNo"),
            payload.get("partno"),
        ]
        for candidate in candidates:
            if candidate is not None and str(candidate).strip():
                return str(candidate).strip()

        return "N/A"
    

    def _flatten_tree_nodes(self, payload: Any) -> list[Dict[str, Any]]:
        if isinstance(payload, list):
            stack = list(payload)
        elif isinstance(payload, dict):
            stack = [payload]
        else:
            return []

        flattened: list[Dict[str, Any]] = []
        child_keys = ("nodes", "children", "subNodes", "items")

        while stack:
            current = stack.pop()
            if not isinstance(current, dict):
                continue
            flattened.append(current)
            for key in child_keys:
                children = current.get(key)
                if isinstance(children, list):
                    stack.extend(children)

        return flattened


    def _fetch_with_retry(self, url: str, params: Optional[Dict[str, Any]] = None) -> Any:
        for attempt in range(1, self.config.retry_count + 1):
            try:
                response = self.session.get(url, params=params, timeout=self.config.timeout)
                response.raise_for_status()
                return response.json()
            except requests.exceptions.RequestException:
                if attempt == self.config.retry_count:
                    raise
                time.sleep(self.config.retry_delay)

        raise RuntimeError("Unexpected retry loop exit")

    def close(self):
        pass  # shared session — do not close
