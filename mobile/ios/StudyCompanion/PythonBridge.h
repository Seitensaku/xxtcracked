#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

NSString * _Nullable StudyPythonCall(NSString *request, NSError **error);
typedef void (^StudyBrowserReply)(NSString * _Nullable response);
typedef void (^StudyBrowserHandler)(NSString *request, StudyBrowserReply reply);
NSString * _Nullable StudyPythonCallWithBrowser(NSString *request, StudyBrowserHandler _Nullable browser, NSError **error);

NS_ASSUME_NONNULL_END
