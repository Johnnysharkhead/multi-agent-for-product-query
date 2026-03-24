import json
import logging
import os
import time
from typing import Any, Dict, Optional
from dataclasses import dataclass
from datetime import datetime

from dotenv import load_dotenv, main
from langchain_community.tools import tool
import requests

load_dotenv()

@tool
def get_property_key(property_wanted: str) -> str:

    """
    The Axis product database contains thousands of properties, but only a subset is relevant for user queries. 
    This tool identifies which property keys are needed to answer a specific question about a product.
    
    **Input:**
    The name of a property that relevant to a user's question about an Axis product (e.g., "aperture", "resolution", "SOC").
    
    **Output:**
    A clear response indicating the property key found or an error message.
    Example: "Property key found: 'aperture' →  Aperture"
    """


    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = PropertyKeyFetcher(config)

    found_keys = []
        
    try:

        result = fetcher.fetch_item() 

        for item in result: 

            property_name = item.get("propertyName", "")
            property_key = item.get("propertyKey", "")
            
            # Check if the property_wanted is a substring of the property name (case-insensitive)
            if property_wanted.lower() in property_name.lower():
                
                print(f"✓ Found match: '{property_name}' →  property key: '{property_key}'")
                
                found_keys.append({
                    "property_name": property_name,
                    "property_key": property_key
                })
                
        if found_keys:
            # Return a clear, structured response
            if len(found_keys) == 1:
                key_info = found_keys[0]
                return f"✓ Property key found for '{property_wanted}':\n  - Property name: {key_info['property_name']}\n  - Property key: {key_info['property_key']}\n\nUse this property key '{key_info['property_key']}' in get_property() calls."
            else:
                response = f"✓ Found {len(found_keys)} matching property keys for '{property_wanted}':\n"
                for idx, key_info in enumerate(found_keys, 1):
                    response += f"\n{idx}. {key_info['property_name']} → property key: '{key_info['property_key']}'"
                response += f"\n\nUse the most relevant property key in get_property() calls."
                return response
        
        else:
            print(f"✗ Property '{property_wanted}' not found in the property key database")
            return f"✗ Error: No property key found for '{property_wanted}'. The property might not exist in the database or might be spelled differently. Try a different property name or check the user's query."
    

    except Exception as e:
        error_msg = f"✗ Error while fetching property key: {str(e)}"
        print(error_msg)
        return error_msg
    
    finally:
        fetcher.close()


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.50.0/properties/"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  
    auth_header: str = "Authorization"  
    auth_prefix: str = "Bearer"  


class PropertyKeyFetcher:
    
    def __init__(self, config: Optional[APIConfig] = None):

        self.config = config or APIConfig() # initialize with default config if not provided
        self.session = requests.Session() # init session for connection pooling

        # set default headers
        self.session.headers["accept"] = "application/json"

        # set authentication settings in header
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip() # Bearer <token>
        self.session.headers[self.config.auth_header] = auth_value # Authorization : Bearer <token>
    
    
    
    def fetch_item(self) -> Dict[str, Any]:

        url = f"{self.config.base_url}"
            
        try:
            data = self._fetch_with_retry(url)
            if data: 
                return data  
            
        except Exception as e:
            print(f"  → Error querying: {e}")
   
        print(f"✗ No results found")
        return None
    

    
    def _fetch_with_retry(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        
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

