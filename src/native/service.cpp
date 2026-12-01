#ifdef HAVE_CONFIG_H
#include "config.h"
#endif

#include <Python.h>
#include <algorithm>
#include <cstdarg>
#include <cstring>
#include <list>
#include <string>
#include <vector>

#include <lib/base/eerror.h>
#include <lib/base/init.h>
#include <lib/base/init_num.h>
#include <lib/gdi/gpixmap.h>
#include <lib/service/event.h>
#include <lib/service/service.h>
#ifdef HAVE_EPG
#include <lib/dvb/epgcache.h>
#endif

// Enigma2 defines these in esubtitle.h, which also pulls the complete DVB
// frontend stack. Keep the identical public page ABI without that dependency.
struct ePangoSubtitlePageElement {
	gRGB m_color;
	bool m_have_color;
	std::string m_pango_line;
	eRect m_area;
	ePangoSubtitlePageElement(const gRGB &color, const std::string &text)
		: m_color(color), m_have_color(true), m_pango_line(text) {}
};

struct ePangoSubtitlePage {
	pts_t m_show_pts;
	int m_timeout;
	std::vector<ePangoSubtitlePageElement> m_elements;
};

namespace {

constexpr int kServiceType = 5003;

class eServiceExteplayer;

struct PyServiceBridge {
	PyObject_HEAD
	eServiceExteplayer *service;
};

class GilLock {
public:
	GilLock() : state(PyGILState_Ensure()) {}
	~GilLock() { PyGILState_Release(state); }

private:
	PyGILState_STATE state;
};

static PyTypeObject BridgeType = {PyVarObject_HEAD_INIT(nullptr, 0)};

class eServiceExteplayer : public sigc::trackable,
		public iPlayableService,
		public iPauseableService,
		public iSeekableService,
		public iAudioTrackSelection,
		public iAudioChannelSelection,
		public iSubtitleOutput,
		public iCueSheet,
		public iServiceInformation {
	DECLARE_REF(eServiceExteplayer);

public:
	explicit eServiceExteplayer(const eServiceReference &ref);
	~eServiceExteplayer();

	RESULT connectEvent(const sigc::slot<void(iPlayableService *, int)> &event, ePtr<eConnection> &connection) override;
	RESULT start() override;
	RESULT stop() override;
#if OPENPLI_ISERVICE_VERSION > 1
	RESULT setTarget(int, bool = false) override { return -1; }
#else
	RESULT setTarget(int) override { return -1; }
#endif
	RESULT seek(ePtr<iSeekableService> &ptr) override { ptr = this; return 0; }
	RESULT pause(ePtr<iPauseableService> &ptr) override { ptr = this; return 0; }
	RESULT info(ePtr<iServiceInformation> &ptr) override { ptr = this; return 0; }
	RESULT audioTracks(ePtr<iAudioTrackSelection> &ptr) override { ptr = this; return 0; }
	RESULT audioChannel(ePtr<iAudioChannelSelection> &ptr) override { ptr = this; return 0; }
	RESULT subtitle(ePtr<iSubtitleOutput> &ptr) override { ptr = this; return 0; }
	RESULT subServices(ePtr<iSubserviceList> &ptr) override { ptr = nullptr; return -1; }
	RESULT frontendInfo(ePtr<iFrontendInformation> &ptr) override { ptr = nullptr; return -1; }
	RESULT timeshift(ePtr<iTimeshiftService> &ptr) override { ptr = nullptr; return -1; }
	RESULT tap(ePtr<iTapService> &ptr) override { ptr = nullptr; return -1; }
	RESULT cueSheet(ePtr<iCueSheet> &ptr) override { ptr = this; return 0; }
	RESULT audioDelay(ePtr<iAudioDelay> &ptr) override { ptr = nullptr; return -1; }
	RESULT rdsDecoder(ePtr<iRdsDecoder> &ptr) override { ptr = nullptr; return -1; }
	RESULT stream(ePtr<iStreamableService> &ptr) override { ptr = nullptr; return -1; }
	RESULT streamed(ePtr<iStreamedService> &ptr) override { ptr = nullptr; return -1; }
	RESULT keys(ePtr<iServiceKeys> &ptr) override { ptr = nullptr; return -1; }
	void setQpipMode(bool, bool) override {}

	RESULT pause() override { return callInt("pause"); }
	RESULT unpause() override { return callInt("resume"); }
	RESULT setSlowMotion(int) override { return -1; }
	RESULT setFastForward(int ratio) override;

	RESULT getLength(pts_t &pts) override;
	RESULT seekTo(pts_t to) override;
	RESULT seekRelative(int direction, pts_t to) override;
	RESULT getPlayPosition(pts_t &pts) override;
	RESULT setTrickmode(int) override { return -1; }
	RESULT isCurrentlySeekable() override;

	int getNumberOfTracks() override;
	RESULT selectTrack(unsigned int index) override;
	RESULT getTrackInfo(iAudioTrackInfo &info, unsigned int index) override;
	int getCurrentTrack() override;
	int getCurrentChannel() override { return STEREO; }
	RESULT selectChannel(int) override { return -1; }

	RESULT enableSubtitles(iSubtitleUser *user, SubtitleTrack &track) override;
	RESULT disableSubtitles() override;
	RESULT getCachedSubtitle(SubtitleTrack &track) override;
	RESULT getSubtitleList(std::vector<SubtitleTrack> &tracks) override;

	PyObject *getCutList() override;
	// Chapters are read-only; user edits and cut execution are unsupported.
	void setCutList(ePyObject) override {}
	void setCutListEnable(int) override {}

	RESULT getName(std::string &name) override;
#ifdef HAVE_EPG
	RESULT getEvent(ePtr<eServiceEvent> &event, int next) override;
#endif
	int getInfo(int what) override;
	std::string getInfoString(int what) override;

	void emit(const std::string &event);
	void setVideo(PyObject *video);
	void showSubtitle(const std::string &text, int timeout);
	void clearSubtitle();

private:
	int callInt(const char *method, const char *format = nullptr, ...);
	bool longAttribute(const char *name, long &value) const;
	PyObject *listAttribute(const char *name) const;
	int trackCount(const char *name) const;
	int currentTrack(const char *listName, const char *currentName) const;
	bool trackAt(const char *listName, unsigned int index, int &id, std::string &description, std::string &language) const;
	void createEngine();
#ifdef HAVE_EPG
	void updateEpg();
#endif

	eServiceReference reference;
	std::string url;
	sigc::signal<void(iPlayableService *, int)> events;
	PyObject *engine;
	PyServiceBridge *bridge;
	bool eventStarted;
	iSubtitleUser *subtitleWidget;
	int width;
	int height;
	int framerate;
	int progressive;
#ifdef HAVE_EPG
	ePtr<eTimer> epgTimer;
	ePtr<eServiceEvent> nowEvent;
	ePtr<eServiceEvent> nextEvent;
#endif
};

DEFINE_REF(eServiceExteplayer);

static std::string dictString(PyObject *dict, const char *key) {
	PyObject *value = PyDict_GetItemString(dict, key);
	if (!value || !PyUnicode_Check(value))
		return std::string();
	const char *text = PyUnicode_AsUTF8(value);
	return text ? text : std::string();
}

static long dictLong(PyObject *dict, const char *key, long fallback = -1) {
	PyObject *value = PyDict_GetItemString(dict, key);
	return value && PyLong_Check(value) ? PyLong_AsLong(value) : fallback;
}

eServiceExteplayer::eServiceExteplayer(const eServiceReference &ref)
	: reference(ref), engine(nullptr), bridge(nullptr), eventStarted(false), subtitleWidget(nullptr),
	  width(-1), height(-1), framerate(-1), progressive(-1) {
	createEngine();
#ifdef HAVE_EPG
	epgTimer = eTimer::create(eApp);
	CONNECT(epgTimer->timeout, eServiceExteplayer::updateEpg);
#endif
}

eServiceExteplayer::~eServiceExteplayer() {
#ifdef HAVE_EPG
	epgTimer->stop();
#endif
	disableSubtitles();
	GilLock lock;
	if (engine) {
		PyObject *result = PyObject_CallMethod(engine, const_cast<char *>("close"), nullptr);
		Py_XDECREF(result);
		if (PyErr_Occurred())
			PyErr_Print();
	}
	if (bridge)
		bridge->service = nullptr;
	Py_CLEAR(engine);
	PyObject *bridgeObject = reinterpret_cast<PyObject *>(bridge);
	Py_XDECREF(bridgeObject);
	bridge = nullptr;
}

void eServiceExteplayer::createEngine() {
	GilLock lock;
	PyObject *api = PyImport_ImportModule("Plugins.SystemPlugins.ExteplayerService.api");
	if (!api) {
		PyErr_Print();
		return;
	}
	PyObject *consume = PyObject_GetAttrString(api, "consumeRequest");
	PyObject *path = PyUnicode_FromString(reference.path.c_str());
	PyObject *request = consume && path ? PyObject_CallFunctionObjArgs(consume, path, nullptr) : nullptr;
	Py_XDECREF(path);
	Py_XDECREF(consume);
	Py_DECREF(api);
	if (!request || request == Py_None) {
		Py_XDECREF(request);
		eWarning("[ExteplayerService] missing or consumed playback request");
		return;
	}
	PyObject *requestUrl = PyObject_GetAttrString(request, "url");
	if (requestUrl && PyUnicode_Check(requestUrl)) {
		const char *text = PyUnicode_AsUTF8(requestUrl);
		if (text)
			url = text;
	}
	Py_XDECREF(requestUrl);

	bridge = PyObject_New(PyServiceBridge, &BridgeType);
	if (bridge)
		bridge->service = this;
	PyObject *module = PyImport_ImportModule("Plugins.SystemPlugins.ExteplayerService.engine");
	PyObject *type = module ? PyObject_GetAttrString(module, "PlayerEngine") : nullptr;
	if (type && bridge)
		engine = PyObject_CallFunctionObjArgs(type, reinterpret_cast<PyObject *>(bridge), request, nullptr);
	Py_XDECREF(type);
	Py_XDECREF(module);
	Py_DECREF(request);
	if (!engine && PyErr_Occurred())
		PyErr_Print();
}

int eServiceExteplayer::callInt(const char *method, const char *format, ...) {
	GilLock lock;
	if (!engine)
		return -1;
	PyObject *result = nullptr;
	if (!format) {
		result = PyObject_CallMethod(engine, const_cast<char *>(method), nullptr);
	} else if (!strcmp(format, "i")) {
		va_list args;
		va_start(args, format);
		int value = va_arg(args, int);
		va_end(args);
		result = PyObject_CallMethod(engine, const_cast<char *>(method), const_cast<char *>("i"), value);
	}
	if (!result) {
		PyErr_Print();
		return -1;
	}
	int value = PyLong_Check(result) ? static_cast<int>(PyLong_AsLong(result)) : -1;
	Py_DECREF(result);
	return value;
}

RESULT eServiceExteplayer::connectEvent(const sigc::slot<void(iPlayableService *, int)> &event, ePtr<eConnection> &connection) {
	connection = new eConnection(static_cast<iPlayableService *>(this), events.connect(event));
	return 0;
}

RESULT eServiceExteplayer::start() {
	if (!eventStarted) {
		events(this, evUpdatedEventInfo);
		events(this, evStart);
		eventStarted = true;
	}
	return callInt("start");
}

RESULT eServiceExteplayer::stop() {
	return callInt("stop");
}

RESULT eServiceExteplayer::setFastForward(int ratio) {
	return ratio == 0 || ratio == 1 ? callInt("resume") : callInt("fastForward", "i", ratio);
}

bool eServiceExteplayer::longAttribute(const char *name, long &value) const {
	GilLock lock;
	if (!engine)
		return false;
	PyObject *object = PyObject_GetAttrString(engine, name);
	if (!object || object == Py_None || !PyLong_Check(object)) {
		Py_XDECREF(object);
		return false;
	}
	value = PyLong_AsLong(object);
	Py_DECREF(object);
	return !PyErr_Occurred();
}

RESULT eServiceExteplayer::getLength(pts_t &pts) {
	long value;
	if (!longAttribute("length_ms", value))
		return -1;
	pts = static_cast<pts_t>(value) * 90;
	return 0;
}

RESULT eServiceExteplayer::getPlayPosition(pts_t &pts) {
	long value;
	if (!longAttribute("position_ms", value))
		return -1;
	pts = static_cast<pts_t>(value) * 90;
	return 0;
}

RESULT eServiceExteplayer::seekTo(pts_t to) {
	return callInt("seekTo", "i", static_cast<int>(std::max<pts_t>(0, to) / 90000));
}

RESULT eServiceExteplayer::seekRelative(int direction, pts_t to) {
	return callInt("seekRelative", "i", static_cast<int>(direction * to / 90000));
}

RESULT eServiceExteplayer::isCurrentlySeekable() {
	long length;
	return longAttribute("length_ms", length) && length > 0 ? 3 : 0;
}

PyObject *eServiceExteplayer::listAttribute(const char *name) const {
	if (!engine)
		return nullptr;
	PyObject *list = PyObject_GetAttrString(engine, name);
	if (!list || !PyList_Check(list)) {
		Py_XDECREF(list);
		return nullptr;
	}
	return list;
}

PyObject *eServiceExteplayer::getCutList() {
	GilLock lock;
	if (!engine)
		return PyList_New(0);
	PyObject *list = listAttribute("cut_list");
	if (!list) {
		if (!PyErr_Occurred())
			PyErr_SetString(PyExc_TypeError, "ExteplayerService cut_list must be a list");
		return nullptr;
	}
	PyObject *result = PyList_GetSlice(list, 0, PyList_Size(list));
	Py_DECREF(list);
	return result;
}

int eServiceExteplayer::trackCount(const char *name) const {
	GilLock lock;
	PyObject *list = listAttribute(name);
	if (!list)
		return 0;
	int size = static_cast<int>(PyList_Size(list));
	Py_DECREF(list);
	return size;
}

bool eServiceExteplayer::trackAt(const char *listName, unsigned int index, int &id, std::string &description, std::string &language) const {
	GilLock lock;
	PyObject *list = listAttribute(listName);
	if (!list || index >= static_cast<unsigned int>(PyList_Size(list))) {
		Py_XDECREF(list);
		return false;
	}
	PyObject *track = PyList_GetItem(list, index);
	bool valid = track && PyDict_Check(track);
	if (valid) {
		id = static_cast<int>(dictLong(track, "id"));
		description = dictString(track, "description");
		language = dictString(track, "language");
	}
	Py_DECREF(list);
	return valid;
}

int eServiceExteplayer::currentTrack(const char *listName, const char *currentName) const {
	long current;
	if (!longAttribute(currentName, current))
		return 0;
	GilLock lock;
	PyObject *list = listAttribute(listName);
	if (!list)
		return 0;
	int result = 0;
	for (Py_ssize_t index = 0; index < PyList_Size(list); ++index) {
		PyObject *track = PyList_GetItem(list, index);
		if (track && dictLong(track, "id") == current) {
			result = static_cast<int>(index);
			break;
		}
	}
	Py_DECREF(list);
	return result;
}

int eServiceExteplayer::getNumberOfTracks() { return trackCount("audio_tracks"); }
RESULT eServiceExteplayer::selectTrack(unsigned int index) { return callInt("selectAudioTrack", "i", index); }
int eServiceExteplayer::getCurrentTrack() { return currentTrack("audio_tracks", "current_audio_id"); }

RESULT eServiceExteplayer::getTrackInfo(iAudioTrackInfo &info, unsigned int index) {
	int id;
	std::string description;
	std::string language;
	if (!trackAt("audio_tracks", index, id, description, language))
		return -1;
	info.m_description = description;
	info.m_language = language;
	return 0;
}

RESULT eServiceExteplayer::getSubtitleList(std::vector<SubtitleTrack> &tracks) {
	tracks.clear();
	int count = trackCount("subtitle_tracks");
	for (int index = 0; index < count; ++index) {
		int id;
		std::string description;
		std::string language;
		if (!trackAt("subtitle_tracks", index, id, description, language))
			continue;
		SubtitleTrack track;
		track.type = 2;
		track.pid = index;
		track.page_number = 1;
		track.magazine_number = 0;
		track.language_code = language;
		tracks.push_back(track);
	}
	return 0;
}

RESULT eServiceExteplayer::enableSubtitles(iSubtitleUser *user, SubtitleTrack &track) {
	if (track.pid < 0 || track.pid >= trackCount("subtitle_tracks"))
		return -1;
	subtitleWidget = user;
	return callInt("selectSubtitleTrack", "i", track.pid);
}

RESULT eServiceExteplayer::disableSubtitles() {
	if (engine)
		callInt("disableSubtitles");
	if (subtitleWidget)
		subtitleWidget->destroy();
	subtitleWidget = nullptr;
	return 0;
}

RESULT eServiceExteplayer::getCachedSubtitle(SubtitleTrack &track) {
	std::vector<SubtitleTrack> tracks;
	if (getSubtitleList(tracks) < 0 || tracks.empty())
		return -1;
	track = tracks.front();
	return 0;
}

RESULT eServiceExteplayer::getName(std::string &name) {
	name = reference.getName();
	if (name.empty())
		name = url;
		size_t n = name.rfind('/');
		if (n != std::string::npos)
			name = name.substr(n + 1);
	return 0;
}

int eServiceExteplayer::getInfo(int what) {
	switch (what) {
		case sVideoWidth: return width;
		case sVideoHeight: return height;
		case sFrameRate: return framerate;
		case sProgressive: return progressive;
		case sAspect:
			return width > 0 && height > 0 ? (width / static_cast<float>(height) > 1.37f ? 3 : 1) : -1;
		case sServiceref:
		case sProvider:
		case sUser + 12:
			return resIsString;
		case sSID:
			return reference.getData(1);
		default:
			return resNA;
	}
}

std::string eServiceExteplayer::getInfoString(int what) {
	switch (what) {
		case sProvider: return url.find("://") != std::string::npos ? "IPTV" : "FILE";
		case sServiceref: return reference.toString();
		default: return std::string();
	}
}

void eServiceExteplayer::emit(const std::string &event) {
	if (event == "start") {
		events(this, evUpdatedInfo);
		events(this, evSeekableStatusChanged);
#ifdef HAVE_EPG
		updateEpg();
#endif
	} else if (event == "stop" || event == "wind_end_forward") {
		events(this, evEOF);
	} else if (event == "wind_end_backward") {
		events(this, evSOF);
	} else if (event == "error") {
		events(this, evUser + 12);
	} else if (event == "cue_sheet") {
		events(this, evCuesheetChanged);
	} else if (event == "updated_info" || event == "audio_tracks" || event == "subtitle_tracks") {
		events(this, evUpdatedInfo);
		if (event == "updated_info")
			events(this, evSeekableStatusChanged);
	}
}

void eServiceExteplayer::setVideo(PyObject *video) {
	if (!video || !PyDict_Check(video))
		return;
	int oldWidth = width;
	int oldHeight = height;
	int oldFramerate = framerate;
	int oldProgressive = progressive;
	width = static_cast<int>(dictLong(video, "width"));
	height = static_cast<int>(dictLong(video, "height"));
	framerate = static_cast<int>(dictLong(video, "framerate"));
	progressive = static_cast<int>(dictLong(video, "progressive"));
	if (width != oldWidth || height != oldHeight)
		events(this, evVideoSizeChanged);
	if (framerate != oldFramerate)
		events(this, evVideoFramerateChanged);
	if (progressive != oldProgressive)
		events(this, evVideoProgressiveChanged);
}

void eServiceExteplayer::showSubtitle(const std::string &text, int timeout) {
	if (!subtitleWidget)
		return;
	ePangoSubtitlePage page;
	page.m_elements.push_back(ePangoSubtitlePageElement(gRGB(0xD0, 0xD0, 0xD0), text.c_str()));
	page.m_timeout = timeout;
	subtitleWidget->setPage(page);
}

void eServiceExteplayer::clearSubtitle() {
	// Older OpenPLi iSubtitleUser has no clearPage(); page timeouts clear it.
}

#ifdef HAVE_EPG
void eServiceExteplayer::updateEpg() {
	bool changed = false;
	ePtr<eServiceEvent> current;
	eServiceReference epgReference(reference);
	epgReference.type = 4097;
	epgReference.path.clear();
	if (eEPGCache::getInstance() && eEPGCache::getInstance()->lookupEventTime(epgReference, -1, current) >= 0) {
		if (!nowEvent || !current || nowEvent->getEventId() != current->getEventId()) {
			nowEvent = current;
			changed = true;
			if (current) {
				time_t nextTime = current->getBeginTime() + current->getDuration();
				ePtr<eServiceEvent> next;
				if (eEPGCache::getInstance()->lookupEventTime(epgReference, nextTime, next) >= 0)
					nextEvent = next;
			}
		}
	}
	epgTimer->startLongTimer(60);
	if (changed)
		events(this, evUpdatedEventInfo);
}

RESULT eServiceExteplayer::getEvent(ePtr<eServiceEvent> &event, int next) {
	event = next ? nextEvent : nowEvent;
	return event ? 0 : -1;
}
#endif

class eStaticExteplayerInfo : public iStaticServiceInformation {
	DECLARE_REF(eStaticExteplayerInfo);
public:
	RESULT getName(const eServiceReference &ref, std::string &name) override {
		name = ref.getName();
		return 0;
	}
	int getLength(const eServiceReference &) override { return -1; }
	int getInfo(const eServiceReference &, int) override { return iServiceInformation::resNA; }
	int isPlayable(const eServiceReference &, const eServiceReference &, bool) override { return 1; }
	long long getFileSize(const eServiceReference &) override { return 0; }
	RESULT getEvent(const eServiceReference &ref, ePtr<eServiceEvent> &event, time_t startTime) override {
		event = nullptr;
#ifdef HAVE_EPG
		if (ref.path.find("://") != std::string::npos) {
			eEPGCache *cache = eEPGCache::getInstance();
			if (cache) {
				eServiceReference epgReference(ref);
				epgReference.type = 4097;
				epgReference.path.clear();
				return cache->lookupEventTime(epgReference, startTime, event);
			}
		}
#else
		(void)ref;
		(void)startTime;
#endif
		return -1;
	}
};

DEFINE_REF(eStaticExteplayerInfo);

class eServiceFactoryExteplayer : public iServiceHandler {
	DECLARE_REF(eServiceFactoryExteplayer);
public:
	eServiceFactoryExteplayer() : infoObject(new eStaticExteplayerInfo) {
		ePtr<eServiceCenter> center;
		eServiceCenter::getPrivInstance(center);
		if (center) {
			std::list<std::string> extensions;
			center->addServiceFactory(kServiceType, this, extensions);
		}
	}
	~eServiceFactoryExteplayer() override {
		ePtr<eServiceCenter> center;
		eServiceCenter::getPrivInstance(center);
		if (center)
			center->removeServiceFactory(kServiceType);
	}
	RESULT play(const eServiceReference &ref, ePtr<iPlayableService> &ptr) override { ptr = new eServiceExteplayer(ref); return 0; }
	RESULT record(const eServiceReference &, ePtr<iRecordableService> &ptr) override { ptr = nullptr; return -1; }
	RESULT list(const eServiceReference &, ePtr<iListableService> &ptr) override { ptr = nullptr; return -1; }
	RESULT info(const eServiceReference &, ePtr<iStaticServiceInformation> &ptr) override { ptr = infoObject; return 0; }
	RESULT offlineOperations(const eServiceReference &, ePtr<iServiceOfflineOperations> &ptr) override { ptr = nullptr; return -1; }
private:
	ePtr<eStaticExteplayerInfo> infoObject;
};

DEFINE_REF(eServiceFactoryExteplayer);
eAutoInitPtr<eServiceFactoryExteplayer> initFactory(eAutoInitNumbers::service + 3, "ExteplayerService");

static void bridgeDealloc(PyServiceBridge *self) {
	Py_TYPE(self)->tp_free(reinterpret_cast<PyObject *>(self));
}

static PyObject *bridgeEmit(PyServiceBridge *self, PyObject *args) {
	const char *event;
	if (!PyArg_ParseTuple(args, "s", &event))
		return nullptr;
	if (self->service)
		self->service->emit(event);
	Py_RETURN_NONE;
}

static PyObject *bridgeSetVideo(PyServiceBridge *self, PyObject *args) {
	PyObject *video;
	if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &video))
		return nullptr;
	if (self->service)
		self->service->setVideo(video);
	Py_RETURN_NONE;
}

static PyObject *bridgeShowSubtitle(PyServiceBridge *self, PyObject *args) {
	const char *text;
	int timeout;
	if (!PyArg_ParseTuple(args, "si", &text, &timeout))
		return nullptr;
	if (self->service)
		self->service->showSubtitle(text, timeout);
	Py_RETURN_NONE;
}

static PyObject *bridgeClearSubtitle(PyServiceBridge *self, PyObject *) {
	if (self->service)
		self->service->clearSubtitle();
	Py_RETURN_NONE;
}

static PyMethodDef bridgeMethods[] = {
	{"emit", reinterpret_cast<PyCFunction>(bridgeEmit), METH_VARARGS, nullptr},
	{"setVideo", reinterpret_cast<PyCFunction>(bridgeSetVideo), METH_VARARGS, nullptr},
	{"showSubtitle", reinterpret_cast<PyCFunction>(bridgeShowSubtitle), METH_VARARGS, nullptr},
	{"clearSubtitle", reinterpret_cast<PyCFunction>(bridgeClearSubtitle), METH_NOARGS, nullptr},
	{nullptr, nullptr, 0, nullptr}
};

static PyModuleDef moduleDefinition = {
	PyModuleDef_HEAD_INIT,
	"_native",
	nullptr,
	-1,
	nullptr,
	nullptr,
	nullptr,
	nullptr,
	nullptr
};

} // namespace

PyMODINIT_FUNC PyInit__native() {
	BridgeType.tp_name = "ExteplayerService.Bridge";
	BridgeType.tp_basicsize = sizeof(PyServiceBridge);
	BridgeType.tp_flags = Py_TPFLAGS_DEFAULT;
	BridgeType.tp_methods = bridgeMethods;
	BridgeType.tp_dealloc = reinterpret_cast<destructor>(bridgeDealloc);
	if (PyType_Ready(&BridgeType) < 0)
		return nullptr;
	PyObject *module = PyModule_Create(&moduleDefinition);
	if (!module)
		return nullptr;
	if (PyModule_AddIntConstant(module, "SERVICE_TYPE", kServiceType) < 0) {
		Py_DECREF(module);
		return nullptr;
	}
	return module;
}