from langchain_photon import photon_channel

# The file name is the channel name: Photon delivers to /channels/photon/events.
channel = photon_channel(
    error_message="Something went wrong on my side. Try again in a minute?",
)
