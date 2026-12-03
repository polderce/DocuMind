import os

# Set the mode before pytest imports test modules and application fixtures.
os.environ["DOCUMIND_ENV"] = "test"
