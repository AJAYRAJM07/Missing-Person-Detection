"""
Integration Module for Missing-Person Detector and Web Dashboard
Connects the detection system with the dashboard server
"""
import requests
import json
from pathlib import Path
from typing import Dict, Optional


class DashboardIntegration:
    """
    Integration layer between detection system and dashboard server.
    Sends updates to the dashboard in real-time.
    """
    
    def __init__(self, dashboard_url: str = "http://localhost:5000"):
        self.dashboard_url = dashboard_url
        self.enabled = False
        self._check_connection()
    
    def _check_connection(self):
        """Check if dashboard server is running"""
        try:
            response = requests.get(f"{self.dashboard_url}/api/stats", timeout=2)
            if response.status_code == 200:
                self.enabled = True
                print("✓ Dashboard integration enabled")
            else:
                print("⚠ Dashboard server not responding")
        except requests.exceptions.RequestException:
            print("⚠ Dashboard server not available (run dashboard_server.py)")
            print("  Detection will continue without dashboard integration")
    
    def update_system_status(self, status: str):
        """
        Update system status (running/stopped)
        
        Args:
            status: 'running' or 'stopped'
        """
        if not self.enabled:
            return
        
        try:
            # This would be sent via WebSocket in production
            # For now, we rely on the file watcher in dashboard_server.py
            pass
        except Exception as e:
            print(f"Dashboard update error: {e}")
    
    def notify_detection(self, person_id: str, person_name: str, 
                        confidence: str, score: float, image_path: str):
        """
        Notify dashboard of new detection
        
        Args:
            person_id: Person ID
            person_name: Person name
            confidence: 'HIGH', 'MED', or 'LOW'
            score: Confidence score (0-1)
            image_path: Path to snapshot image
        """
        if not self.enabled:
            return
        
        # The file watcher in dashboard_server.py automatically picks up new images
        # This method is here for future direct API integration if needed
        pass
    
    def get_current_config(self) -> Optional[Dict]:
        """
        Get current configuration from dashboard
        
        Returns:
            Dict with configuration or None if unavailable
        """
        if not self.enabled:
            return None
        
        try:
            response = requests.get(f"{self.dashboard_url}/api/config", timeout=2)
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            print(f"Error fetching config from dashboard: {e}")
        
        return None
    
    def update_camera_status(self, camera_index: int, status: str, name: str):
        """
        Update camera status
        
        Args:
            camera_index: Camera index
            status: 'active', 'disconnected', or 'error'
            name: Camera name/description
        """
        if not self.enabled:
            return
        
        # Dashboard tracks this through log entries
        pass


# Example usage in the main detection script:
"""
# At the top of your detection script, add:
from dashboard_integration import DashboardIntegration

# In your main() function, before the loop:
dashboard = DashboardIntegration()
dashboard.update_system_status('running')

# When a match is detected:
dashboard.notify_detection(
    person_id=entry['id'],
    person_name=entry['name'],
    confidence=confidence,
    score=best_sim,
    image_path=str(path)
)

# On shutdown:
dashboard.update_system_status('stopped')
"""