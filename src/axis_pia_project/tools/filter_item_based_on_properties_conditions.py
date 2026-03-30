import json
import logging
import os
import time
from typing import Any, Dict, Optional
from dataclasses import dataclass
from datetime import datetime

from dotenv import load_dotenv
from langchain_community.tools import tool
import requests

load_dotenv()

@tool
def filter_item_based_on_properties_conditions(property_conditions: str) -> str:
    """
    [Step 4 of 4] Queries the PIA API to filter products by property conditions. Returns matching itemIds.
    
    IMPORTANT: Only call this tool AFTER completing Steps 1-3:
    - Step 1: convert_natural_language_to_property_conditions (parse user intent)
    - Step 2: get_property_key (resolve property names → exact API keys)
    - Step 3: get_property_distinct_values (validate values against real API data)
    
        Input:
                property_conditions (str):
                        Backward-compatible input formats:
                        1) Legacy format (property map only):
                             '{"<apiPropertyKey>": "<searchCondition>"}'
                        2) Extended format (property map + scope):
                             '{
                                 "propertyFilterMap": {"<apiPropertyKey>": "<searchCondition>"},
                                 "granularity": ["Series"|"Model"|"Product"|"ProductVariant"|"SalesUnit"|"Lines"],
                                 "includesubcategories": true,
                                 "vendorType": "Axis",
                                 "fields": "state,projectId" (optional; /search only supports specific field names)
                             }'
        
        Search condition syntax:
            - Equality:    "7E7.1" or "=7E7.1"
            - Greater than: ">500"
            - Less than:    "<1000"
            - Contains:     "~=thermal"
            - Negation:     "!discontinued" (must use OR logic only)
            - OR logic:     "7E7.1 OR 7E7.2"
            - AND logic:    ">500 <1000" (space-separated, default)
            - Missing prop: "--" (items lacking this property)
        
        Examples:
            '{"hwId": "7E7.1 OR 7E7.2"}'
            '{"maxVideoResolution": "1920x1080"}'
            '{"maxVideoResolution": "1920x1080", "hwId": "7E7.1 OR 7E7.2"}'
    
    Output:
        A list of matching items/nodes, filtered by requested granularity.
        Returns error message if no items match.
    """

    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = itemIdFetcher(config)
    
    try:
        # Call the fetcher to get itemId based on the item name, which will try different types (Product, ProductVariant, SalesUnit)
        result = fetcher.fetch_item(property_conditions)
        
        if not result:
            return "Error: No itemId found for this product name with the given property conditions."
        
        return result

    except Exception as e:
        return f"Error: {str(e)}"
    
    finally:
        fetcher.close()


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  
    auth_header: str = "Authorization"  
    auth_prefix: str = "Bearer"  


class itemIdFetcher:

    ALLOWED_SEARCH_FIELDS = {
        "state",
        "projectId",
        "productDataMaintainerId",
        "isEditable",
        "editableReason",
        "isStateEditable",
        "stateEditableReason",
        "isMatch",
    }
    
    def __init__(self, config: Optional[APIConfig] = None):

        self.config = config or APIConfig() # initialize with default config if not provided
        self.session = requests.Session() # init session for connection pooling

        # set default headers
        self.session.headers["accept"] = "application/json"

        # set authentication settings in header
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip() # Bearer <token>
        self.session.headers[self.config.auth_header] = auth_value # Authorization : Bearer <token>
    
    
    
    def fetch_item(self, property_conditions: str) -> Dict[str, Any]:

        property_filter_map, granularity, extra_params = self._parse_search_input(property_conditions)

        api_call_parameters = {
            "vendorType": extra_params.get("vendorType", "Axis"),
            "includesubcategories": extra_params.get("includesubcategories", True),
            "propertyFilterMap": json.dumps(property_filter_map),
        }

        requested_fields = extra_params.pop("fields", None)
        normalized_fields = self._normalize_search_fields(requested_fields)
        if normalized_fields:
            api_call_parameters["fields"] = ",".join(normalized_fields)

        optional_keys = [
            "q", "category", "categories", "id", "parentId", "subNodesAsRoot",
            "depth", "activeonly", "fromIndex", "count", "supportedFilterMap",
            "changedAfter", "state", "vendor", "includeProductSiblings"
        ]
        for key in optional_keys:
            if key in extra_params and extra_params[key] is not None:
                value = extra_params[key]
                if isinstance(value, (dict, list)):
                    api_call_parameters[key] = json.dumps(value)
                else:
                    api_call_parameters[key] = value

        url = f"{self.config.base_url}/search"

        print(f"\nQuerying /search with granularity: {granularity}")

        data = self._fetch_with_retry(url, api_call_parameters)
        filtered_nodes = self._filter_nodes_by_granularity(data, granularity)

        if filtered_nodes:
            print(f"\n✓ Total found after granularity filter: {len(filtered_nodes)} item(s)")
            return filtered_nodes

        print("\n✗ No results found after applying property filters and granularity.")
        return None

    def _parse_search_input(self, property_conditions: Any) -> tuple[Dict[str, Any], list[str], Dict[str, Any]]:
        if isinstance(property_conditions, str):
            try:
                parsed_input = json.loads(property_conditions)
            except json.JSONDecodeError:
                from urllib.parse import unquote
                decoded = unquote(property_conditions)
                parsed_input = json.loads(decoded)
        else:
            parsed_input = property_conditions

        if not isinstance(parsed_input, dict):
            raise ValueError("property_conditions must be a JSON object.")

        if "propertyFilterMap" in parsed_input:
            property_filter_map = parsed_input.get("propertyFilterMap")
            extra_params = {k: v for k, v in parsed_input.items() if k != "propertyFilterMap"}
        else:
            property_filter_map = parsed_input
            extra_params = {}

        if isinstance(property_filter_map, str):
            property_filter_map = json.loads(property_filter_map)

        if not isinstance(property_filter_map, dict):
            raise ValueError("propertyFilterMap must be a JSON object.")

        granularity = self._normalize_granularity(extra_params.pop("granularity", None))
        return property_filter_map, granularity, extra_params

    def _normalize_granularity(self, raw_granularity: Any) -> list[str]:
        default_granularity = ["Product", "ProductVariant"]
        allowed_types = {"Series", "Model", "Product", "ProductVariant", "SalesUnit", "Lines"}

        if raw_granularity is None:
            return default_granularity

        if isinstance(raw_granularity, str):
            granularity_list = [raw_granularity]
        elif isinstance(raw_granularity, list):
            granularity_list = raw_granularity
        else:
            return default_granularity

        normalized = []
        for item in granularity_list:
            if not isinstance(item, str):
                continue
            candidate = item.strip()
            if not candidate:
                continue
            candidate_lower = candidate.lower()
            mapped = None
            for type_name in allowed_types:
                if type_name.lower() == candidate_lower:
                    mapped = type_name
                    break
            if mapped and mapped not in normalized:
                normalized.append(mapped)

        return normalized or default_granularity

    def _filter_nodes_by_granularity(self, payload: Any, granularity: list[str]) -> list[Dict[str, Any]]:
        all_nodes = self._flatten_tree_nodes(payload)

        if not all_nodes:
            return []

        nodes_with_type = [node for node in all_nodes if isinstance(node, dict) and node.get("type")]
        if not nodes_with_type:
            return all_nodes if isinstance(all_nodes, list) else []

        filtered = [node for node in nodes_with_type if node.get("type") in granularity]
        return filtered

    def _normalize_search_fields(self, raw_fields: Any) -> list[str]:
        if raw_fields is None:
            return []

        if isinstance(raw_fields, str):
            candidates = [field.strip() for field in raw_fields.split(",") if field.strip()]
        elif isinstance(raw_fields, list):
            candidates = [str(field).strip() for field in raw_fields if str(field).strip()]
        else:
            return []

        normalized = []
        for field in candidates:
            if field in self.ALLOWED_SEARCH_FIELDS and field not in normalized:
                normalized.append(field)

        if candidates and not normalized:
            print(
                "  → Ignoring unsupported 'fields' for /search. "
                f"Allowed: {sorted(self.ALLOWED_SEARCH_FIELDS)}"
            )

        return normalized

    def _flatten_tree_nodes(self, payload: Any) -> list[Dict[str, Any]]:
        if isinstance(payload, list):
            stack = list(payload)
        elif isinstance(payload, dict):
            stack = [payload]
        else:
            return []

        flattened: list[Dict[str, Any]] = []
        child_keys = ("children", "subNodes", "nodes", "items")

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
                
                # when 404, check if the response message contains "does not contain any items", which means there is no item for this type, then return empty result instead of raising exception
                if response.status_code == 404:
                    try:
                        error_data = response.json()
                        if "does not contain any items" in error_data.get("message", ""):
                            print(f"  → No items found for this type")
                            return {} # there is no item for this type, and it can try other types
                    except:
                        pass
                
                response.raise_for_status() # raise exception for other 4xx/5xx errors


                data = response.json()


                return data # return the result if the API call is successful
            
            except requests.exceptions.RequestException as e:
                if attempt < self.config.retry_count:
                    print(f"  → Attempt {attempt} failed, retrying...")
                    time.sleep(self.config.retry_delay)
                else:
                    print(f"  → Error: {e}")
                    raise
        
        raise RuntimeError("Unexpected retry loop exit")
    
    def close(self):
        self.session.close()


