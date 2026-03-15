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
        property_conditions (str): A JSON string using exact API property keys and validated values.
        Format: '{"<apiPropertyKey>": "<searchCondition>"}'
        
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
        A list of matching items, each containing id and name.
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
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.31.0"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  
    auth_header: str = "Authorization"  
    auth_prefix: str = "Bearer"  


class itemIdFetcher:
    
    def __init__(self, config: Optional[APIConfig] = None):

        self.config = config or APIConfig() # initialize with default config if not provided
        self.session = requests.Session() # init session for connection pooling

        # set default headers
        self.session.headers["accept"] = "application/json"

        # set authentication settings in header
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip() # Bearer <token>
        self.session.headers[self.config.auth_header] = auth_value # Authorization : Bearer <token>
    
    
    
    def fetch_item(self, property_conditions: str) -> Dict[str, Any]:

        result = [] # in some cases, there might be multiple itemIds for one product name with different property conditions, so we store them in a list. The property query agent can decide how to use them (e.g., use the first one, or iterate through all of them).

        typeList = ["Product", "ProductVariant"] 

        # Parse property_conditions if it's a JSON string
        if isinstance(property_conditions, str):
            try:
                property_filter = json.loads(property_conditions)
            except json.JSONDecodeError:
                # If it's already a URL-encoded string, decode it first
                from urllib.parse import unquote
                decoded = unquote(property_conditions)
                property_filter = json.loads(decoded)
        else:
            property_filter = property_conditions


        for type_name in typeList:
            print(f"\nQuerying type: {type_name}")

            api_call_parameters = {
                "type": type_name,
                "vendorType": "Axis",
                #"q": "M50",
                "supportedRegExp": "true", 
                "pageLimit": 10,
                "pageNum": 1,
                "propertyFilterMap": json.dumps(property_filter), # pass the property conditions to the API for filtering
                "fields": "none,id,name"
            }    
            
            url = f"{self.config.base_url}/items"
            
            try:
                data = self._fetch_with_retry(url, api_call_parameters)

                if data: 
                    result = result + data # return the result if found any itemId for this type, otherwise try the next type
                    print(f"  → Found item(s) with id(s): {data}")  
                
            except Exception as e:
                print(f"  → Error querying {type_name}: {e}")
                continue
        
        if result:
            print(f"\n✓ Total found: {len(result)} item(s)")
            return result
        
        print(f"\n✗ No results found in any type.")
        return None
    

    def _fetch_with_retry(self, url: str, params: Optional[Dict[str, Any]] = None) -> list[Dict[str, Any]]:
        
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


