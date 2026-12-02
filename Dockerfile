# pcs-docker
# A container setup with an installation of pcs.

# Use the SO ocs image as a base
# (As of Mar 2025) Uses Ubuntu 22.04, installs Python, makes venv
FROM simonsobs/ocs:v0.11.3-19-gd729e04

# Install addition network related packages for ACU interface agent
RUN apt-get update -y && apt-get install -y iputils-ping \
    curl

RUN apt-get install -y libusb-1.0-0-dev libusb-1.0-0 && rm -rf /var/lib/apt/lists/*1~RUN apt-get update && apt-get install -y libusb-1.0-0-dev libusb-1.0-0 && rm -rf /var/lib/apt/lists/*

# Install rsync for bookbinding agent to make local copies of hk files
RUN apt-get update -y && apt-get install -y rsync

# Copy in and install requirements
COPY requirements.txt /app/pcs/requirements.txt
WORKDIR /app/pcs/
RUN python -m pip install -r requirements.txt

# Copy the current directory contents into the container at /app
COPY . /app/pcs/

# Install pcs
RUN python -m pip install .

# Reset workdir to avoid local imports
WORKDIR /

# Run agent on container startup
ENTRYPOINT ["dumb-init", "ocs-agent-cli"]
