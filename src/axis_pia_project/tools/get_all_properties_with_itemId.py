
import os
import time
from typing import Any, Dict, Optional
from dataclasses import dataclass
from datetime import datetime
from xml.sax.handler import all_properties

from dotenv import load_dotenv
from langchain_community.tools import tool
import requests

load_dotenv()

@tool
def get_all_properties(item_id: str) -> str:
    """
    Query all property information for a given product from PIA API.

    Use this tool when you need to find:
    - All properties and their main values for a specific product

    Input: itemId (number only, e.g., "58170")

    Output: Structured list of all related products properties with their keys, values, and types
    """

    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = APIFetcher(config)
    
    try:
        data = fetcher.fetch_item(item_id)

        return _format_product_data(item_id, data)
    
    except Exception as e:
        return f"Error: {str(e)}"
    
    


def _format_product_data(item_id: str, data: list) -> str:
    """Format raw PIA API response into a structured, readable summary."""
    
    sections = []
    
    # === All Properties ===
   
    if isinstance(data, list) and data:
        for rel in data:
            property_name = rel.get("propertyName", [])
            property_key = rel.get("propertyKey", [])
            property_value = rel.get("value", [])

            if rel:
                single_property = [f"[Property: {property_name}] (Key: {property_key}, Value: {property_value})"]
                sections.append("\n".join(single_property))

        print(f"✓ Found {len(sections)} items for : {item_id}")
    
    if sections:
        result = f"=== All Product Properties for Item {item_id} ===\n" + "\n".join(sections)
    else:
        result = f"=== All Product Properties for Item {item_id} ===\nNo properties found."
    
    return result


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.31.0"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  
    auth_header: str = "Authorization" 
    auth_prefix: str = "Bearer" 


class APIFetcher:
    
    def __init__(self, config: Optional[APIConfig] = None):

        self.config = config or APIConfig() # initialize with default config if not provided
        self.session = requests.Session() # init session for connection pooling
        
        # set default headers
        self.session.headers["accept"] = "application/json" # tell the server we want JSON response

        # set authentication settings in header
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip() # Bearer <token>
        self.session.headers[self.config.auth_header] = auth_value # Authorization : Bearer <token>
    
    
    
    def fetch_item(self, item_id: str) -> Dict[str, Any]:

        url = f"{self.config.base_url}/items/{item_id}/properties"
        return self._fetch_with_retry(url)
    
    def _fetch_with_retry(self, url: str) -> Dict[str, Any]:

        
        for attempt in range(1, self.config.retry_count + 1):
            
            try:
                response = self.session.get(url, timeout=self.config.timeout)
                response.raise_for_status()
                
                data = response.json()
                return data
            
            except requests.exceptions.RequestException as e:
                
                if attempt == self.config.retry_count:
                    raise
                time.sleep(self.config.retry_delay)
        
        raise RuntimeError("Unexpected retry loop exit")
    
    def close(self):
        self.session.close()


def main():
    test_item_id = "68003"  # example itemId for testing
    print(get_all_properties(test_item_id))

if __name__ == "__main__":
    main()