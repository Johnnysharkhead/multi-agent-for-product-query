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
def get_property(item_id: str, property_key: str) -> Dict[str, str]:

    """
    This tool retrieves the value of a specific property for a given item from the PIA API, using the item ID and the property key.
    
    **Input:**
    The item ID and the property key of a property that is relevant to a user's question about an Axis product.
    
    **Output:**
    The value of the specified property for the given item.
    For example, if the user wants to know the "System-on-chip" of AXIS Q6074, the input will be item_id="58173" and property_key="platform", and the output will be the value of the "platform" property for the item with ID 58173, which is "ARTPEC-7".
    """


    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = PropertyKeyFetcher(config)
        
    try:

        result = fetcher.fetch_item(item_id=item_id, property_key=property_key) 
        return result
    
    except Exception as e:
        return {"item_id": item_id, "property_key": property_key, "error": f"Error: {str(e)}"}
    
    finally:
        fetcher.close()


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.31.0/items"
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
    
    
    
    def fetch_item(self, item_id: str, property_key: str) -> Dict[str, Any]:

        url = f"{self.config.base_url}/{item_id}/properties/{property_key}"
            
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



"""
def main():
    result = get_property("44539", "platform")
    print(result)
    

if __name__ == "__main__":
    main()
"""