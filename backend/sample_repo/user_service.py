"""User service module with too_many_parameters smell."""

def create_user_profile(
    first_name: str,
    last_name: str,
    email: str,
    phone: str,
    address: str,
    city: str,
    zip_code: str,
) -> dict:
    """Deliberately contains > 5 parameters."""
    return {
        "name": f"{first_name} {last_name}",
        "email": email,
        "phone": phone,
        "address": f"{address}, {city} {zip_code}",
    }
